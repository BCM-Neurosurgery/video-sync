"""Read Blackrock NEV files.

Module-level functions read the file directly, without brpylib: the basic
header, the data packets in bounded blocks, and the sync serials (five 7-bit
bytes sent as digital events). The Nev class loads a whole file with brpylib.
"""

import struct
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from pyvideosync.clock_fit.models import SERIAL_EVENT_COLUMNS
from pyvideosync.utils import (
    INT64_MAX,
    fill_missing_serials_with_gap,
    ts2min,
    ts2unix,
    to_16bit_binary,
    fill_missing_data,
)


BASIC_HEADER_BYTES = 336
PACKETS_PER_READ = 16384
DIGITAL_PACKET_ID = 0
SERIAL_BYTE_REASON = 129   # digital-event insertion reason of one serial byte
SERIAL_BYTE_COUNT = 5      # a serial is five 7-bit bytes, least significant first


@dataclass(frozen=True)
class NevHeader:
    """The NEV basic-header fields needed to read its data packets."""

    file_spec: tuple[int, int]
    header_bytes: int
    packet_bytes: int
    tick_hz: int
    time_origin_fields: tuple  # the header's SYSTEMTIME: year, month, weekday, day, hour, minute, second, ms
    extended_header_count: int

    @property
    def time_origin(self) -> datetime:
        """The header's time origin (UTC, without tzinfo). Parsed on use, since serial decoding does not need it."""
        year, month, _, day, hour, minute, second, millisecond = self.time_origin_fields
        return datetime(year, month, day, hour, minute, second, millisecond * 1000)

    def require_file_spec_3(self, purpose, nev_path):
        """Raise ValueError unless the file is NEV FileSpec 3.0."""
        if self.file_spec != (3, 0):
            raise ValueError(f"{purpose} requires NEV 3.0: {nev_path}")


def read_nev_header(nev_path) -> NevHeader:
    """Read and check the NEV basic header."""
    with Path(nev_path).open("rb") as stream:
        header = stream.read(BASIC_HEADER_BYTES)
    if len(header) != BASIC_HEADER_BYTES or header[:8] != b"BREVENTS":
        raise ValueError(f"invalid or truncated NEV header: {nev_path}")
    header_bytes, packet_bytes, tick_hz = struct.unpack_from("<III", header, 12)
    extended_header_count = struct.unpack_from("<I", header, 332)[0]
    if (
        header_bytes < BASIC_HEADER_BYTES + 32 * extended_header_count
        or tick_hz == 0
        or not 12 <= packet_bytes <= 256
        or packet_bytes % 4
    ):
        raise ValueError(f"invalid NEV timing/packet metadata: {nev_path}")
    time_origin_fields = struct.unpack_from("<8H", header, 28)
    return NevHeader((header[8], header[9]), header_bytes, packet_bytes, tick_hz, time_origin_fields, extended_header_count)


def iter_nev_packets(nev_path, header: NevHeader, fields: dict):
    """Yield the data packets in blocks, checking that ticks never go backwards.

    Each block is a structured array with "tick", "packet_id" and the extra
    fields, given as {name: (numpy format, byte offset in the packet)}.
    """
    packet_dtype = np.dtype({
        "names": ["tick", "packet_id", *fields],
        "formats": ["<u8", "<u2", *(fmt for fmt, _ in fields.values())],
        "offsets": [0, 8, *(offset for _, offset in fields.values())],
        "itemsize": header.packet_bytes,
    })
    payload_bytes = Path(nev_path).stat().st_size - header.header_bytes
    if payload_bytes <= 0 or payload_bytes % header.packet_bytes:
        raise ValueError(f"empty or truncated NEV packet data: {nev_path}")
    previous_tick = None
    with Path(nev_path).open("rb") as stream:
        stream.seek(header.header_bytes)
        while payload_bytes:
            block_bytes = min(payload_bytes, header.packet_bytes * PACKETS_PER_READ)
            block = stream.read(block_bytes)
            if len(block) != block_bytes:
                raise ValueError(f"truncated NEV packet data: {nev_path}")
            packets = np.frombuffer(block, dtype=packet_dtype)
            ticks = packets["tick"]
            if ticks.max() > INT64_MAX:
                raise ValueError(f"NEV timestamps exceed the int64 range: {nev_path}")
            if (previous_tick is not None and int(ticks[0]) < previous_tick) or np.any(ticks[1:] < ticks[:-1]):
                raise ValueError(f"NEV timestamp reset or out-of-order packets: {nev_path}")
            previous_tick = int(ticks[-1])
            yield packets
            payload_bytes -= block_bytes


def decode_serial(byte_values) -> int:
    """Combine 7-bit serial bytes, least significant first, into one number."""
    return sum(value << (7 * position) for position, value in enumerate(byte_values))


def read_observed_serial_events(nev_path, expected_tick_hz) -> pd.DataFrame:
    """Return one row per complete sync serial (SERIAL_EVENT_COLUMNS): its value and the tick of its first byte.

    A complete serial is exactly five serial bytes between other digital
    events. Incomplete or overlong runs are skipped; nothing is filled in
    (unlike Nev.get_chunk_serial_df). Requires NEV FileSpec 3.0.
    """
    header = read_nev_header(nev_path)
    header.require_file_spec_3("Sync serial decoding", nev_path)
    if header.tick_hz != expected_tick_hz:
        raise ValueError(f"NEV tick rate {header.tick_hz} Hz differs from the expected {expected_tick_hz} Hz")
    if header.packet_bytes < 16:
        raise ValueError(f"NEV packets are too small for digital events: {nev_path}")

    events, run_ticks, run_values = [], [], []

    def close_run():
        if len(run_values) == SERIAL_BYTE_COUNT:
            if any(not 0 <= value < 128 for value in run_values):
                raise ValueError("NEV serial packet contains a non-7-bit value")
            events.append((decode_serial(run_values), run_ticks[0]))
        run_ticks.clear()
        run_values.clear()

    for packets in iter_nev_packets(nev_path, header, {"reason": ("u1", 10), "value": ("<u2", 12)}):
        digital = packets[packets["packet_id"] == DIGITAL_PACKET_ID]
        for tick, reason, value in zip(digital["tick"].tolist(), digital["reason"].tolist(), digital["value"].tolist()):
            if reason != SERIAL_BYTE_REASON:
                close_run()
                continue
            run_ticks.append(tick)
            run_values.append(value)
    close_run()
    return pd.DataFrame(events, columns=list(SERIAL_EVENT_COLUMNS))


class Nev:
    """
    Read NEV file into object
    """

    def __init__(self, path):
        from brpylib import NevFile  # imported here so the functions above do not need brpylib

        self.path = path
        self.nevObj = NevFile(path)
        self.nevDict = vars(self.nevObj)
        self.nevData = self.nevObj.getdata()
        self.nevObj.close()
        self.init_vars()

    def init_vars(self):
        """
        Initialize other variables
        """
        self.basic_header = self.nevDict["basic_header"]
        self.extended_headers = self.nevDict["extended_headers"]
        self.timestampResolution = self.get_basic_header()["TimeStampResolution"]
        self.timeOrigin = self.get_basic_header()["TimeOrigin"]
        self.start_timestamp = self.get_data()["digital_events"]["TimeStamps"][0]
        self.end_timestamp = self.get_data()["digital_events"]["TimeStamps"][-1]
        self.duration_s = self.end_timestamp - self.start_timestamp + 1
        self.duration_readable = self.get_duration_readable()

    def get_timestampResolution(self):
        return self.timestampResolution

    def get_start_timestamp(self):
        return self.start_timestamp

    def get_end_timestamp(self):
        return self.end_timestamp

    def get_duration_s(self):
        return self.duration_s

    def get_duration_readable(self):
        return ts2min(self.get_duration_s(), self.get_timestampResolution())

    def get_basic_header(self) -> dict:
        return self.basic_header

    def get_extended_headers(self) -> list:
        return self.extended_headers

    def get_num_electrodeID(self):
        """
        Return number of distinct ElectrodeID
        """
        electrodeIDset = set()
        for extended_header in self.nevDict["extended_headers"]:
            if "ElectrodeID" in extended_header:
                electrodeIDset.add(extended_header["ElectrodeID"])
        return len(electrodeIDset)

    def get_num_channels(self):
        """
        Get number of channels from spike_events
        """
        return len(set(self.nevData["spike_events"]["Channel"]))

    def get_time_origin(self):
        """
        Return the time origin
        """
        return self.timeOrigin

    def get_data(self):
        return self.nevData

    def bits_to_decimal(self, nums: list) -> int:
        """
        nums: [19, 101, 37, 0, 0]

        Returns:
        619155
        """
        return decode_serial(nums)

    def get_digital_events_df(self):
        """
        Just get the unmodified digital_events in df
        Returns
                InsertionReason 	TimeStamps 	UnparsedData
        0 	1 	                1345817 	65319
        1 	1 	                1345818 	65535
        2 	129 	            1345819 	40
        3 	129 	            1345822 	76
        4 	129 	            1345825 	35
        """
        return pd.DataFrame.from_records(self.get_data()["digital_events"])

    def get_cleaned_digital_events_df(self):
        """
        only keep the rows which satisfy
        1. InsertionReason == 129
        2. the length of such group is 5
        3. 0 <= UnparsedData <= 127 (should be true enforced by hardware)

        Returns
            InsertionReason 	TimeStamps 	UnparsedData
        2 	129 	            1345819 	40
        3 	129 	            1345822 	76
        4 	129 	            1345825 	35
        5 	129 	            1345828 	0
        6 	129 	            1345831 	0
        """
        digital_events_df = self.get_digital_events_df()
        # True indicates a change from 1 -> 129 or 129 -> 1
        digital_events_df["group"] = (
            digital_events_df["InsertionReason"]
            != digital_events_df["InsertionReason"].shift(1)
        ).cumsum()
        # Count the size of each group and assign True where the group size
        # is 5 and the reason is 129
        digital_events_df["keeprows"] = digital_events_df.groupby("group")[
            "InsertionReason"
        ].transform(lambda x: (x == 129) & (x.size == 5))
        digital_events_df = digital_events_df[digital_events_df["keeprows"] == True]
        digital_events_df = digital_events_df.drop(["group", "keeprows"], axis=1)
        return digital_events_df

    def get_chunk_serial_df_original(self):
        assert self.has_unparsed_data()
        df = self.get_cleaned_digital_events_df()
        results = []
        for i in range(0, len(df), 5):
            group = df.iloc[i : i + 5]
            if len(group) == 5:
                nums = [x for x in group["UnparsedData"]]
                decimal_number = self.bits_to_decimal(nums)
                timestamp = group["TimeStamps"].iloc[0]
                unixTime = ts2unix(self.timeOrigin, self.timestampResolution, timestamp)
                results.append((timestamp, decimal_number, unixTime))
        return pd.DataFrame.from_records(
            results, columns=["TimeStamps", "chunk_serial", "UTCTimeStamp"]
        )

    def get_chunk_serial_df(
        self,
        timestamp_byte: str = "first",
        reference_time_origin=None,
        reference_start_timestamp: int | None = None,
    ):
        """Reconstruct chunk serial numbers from grouped digital events.

        Processes the cleaned digital events DataFrame by grouping every five consecutive rows,
        reconstructing each chunk serial number from the grouped 7-bit encoded values, and
        associating it with a corresponding timestamp. The timestamp used for each group
        can be explicitly selected as either the first or last byte in the group.

        Args:
            timestamp_byte (str, optional): Which byte's timestamp to use ('first' or 'last').
                Defaults to 'first'. Use 'last' if you want the timestamp representing
                the full completion of the serial transmission (recommended for accurate synchronization).
            reference_time_origin (datetime, optional): UTC time origin for a shared
                timestamp anchor, such as the paired raw NS5 or the first raw NEV
                used to build a stitched file.
            reference_start_timestamp (int, optional): Timestamp at that shared
                anchor. When both reference values are supplied, UTC is calculated
                from the current NEV timestamp's offset to this anchor.

        Returns:
            pd.DataFrame: A DataFrame containing:
                - `TimeStamps`: Timestamp from the NEV data (based on selected byte).
                - `chunk_serial`: Reconstructed chunk serial number.
                - `UTCTimeStamp`: Human-readable UTC timestamp.

        Raises:
            AssertionError: If unparsed data is unavailable or timestamp_byte parameter is invalid.

        Example:
            >>> nev.get_chunk_serial_df(timestamp_byte='last')
                    TimeStamps  chunk_serial              UTCTimeStamp
            0         1345819       583208  2023-05-02 21:48:17.195433
            1         1346821       583209  2023-05-02 21:48:17.228833
        """
        assert self.has_unparsed_data(), "No unparsed data available."
        assert timestamp_byte in [
            "first",
            "last",
        ], "timestamp_byte must be either 'first' or 'last'"
        if (reference_time_origin is None) != (reference_start_timestamp is None):
            raise ValueError(
                "reference_time_origin and reference_start_timestamp must be "
                "supplied together"
            )

        df = self.get_cleaned_digital_events_df()
        results = []
        time_origin = reference_time_origin or self.timeOrigin
        timestamp_offset = int(reference_start_timestamp or 0)

        for i in range(0, len(df), 5):
            group = df.iloc[i : i + 5]
            if len(group) == 5:
                nums = group["UnparsedData"].tolist()
                decimal_number = self.bits_to_decimal(nums)

                # explicitly choose which byte's timestamp to use
                if timestamp_byte == "first":
                    timestamp = group["TimeStamps"].iloc[0]
                else:  # timestamp_byte == 'last'
                    timestamp = group["TimeStamps"].iloc[-1]

                unix_time = ts2unix(
                    time_origin,
                    self.timestampResolution,
                    int(timestamp) - timestamp_offset,
                )
                results.append((timestamp, decimal_number, unix_time))

        # Explicitly fill missing serials if necessary
        results = fill_missing_serials_with_gap(results)

        return pd.DataFrame.from_records(
            results, columns=["TimeStamps", "chunk_serial", "UTCTimeStamp"]
        )

    def has_unparsed_data(self):
        """
        Return True if nev file has UnparsedData
        """
        if (
            "digital_events" in self.get_data()
            and "UnparsedData" in self.get_data()["digital_events"]
            and len(self.get_data()["digital_events"]["UnparsedData"]) > 0
        ):
            return True
        return False

    def plot_cam_exposure_all(
        self,
        save_path: str,
        start: int,
        end: int,
        ax=None,
    ) -> None:
        """Plot cam exposure signals for all cameras

        Args:
            save_path (str): Path to save the plot (optional, defaults to None).
            start (int): Starting index for slicing the data (optional, defaults to None).
            end (int): Ending index for slicing the data (optional, defaults to None).
            ax (matplotlib.axes.Axes): Existing matplotlib axis to draw on (optional).
        """
        import matplotlib.pyplot as plt  # only needed for plotting

        # get digital events df
        digital_events_df = self.get_digital_events_df()

        # only keep the part where InsertionReason == 1
        digital_events_df = digital_events_df[digital_events_df["InsertionReason"] == 1]

        # get a subset of digital events df if first_n_rows is specified
        if start is not None and end is not None:
            digital_events_df_small = digital_events_df.iloc[start:end].copy()
        else:
            digital_events_df_small = digital_events_df.copy()

        # Format UnparsedData to 16-bit
        digital_events_df_small.loc[:, "UnparsedDataBin"] = digital_events_df_small[
            "UnparsedData"
        ].apply(lambda x: to_16bit_binary(x))

        # plot
        if ax is None:
            fig, ax = plt.subplots(figsize=(15, 10))

        for i in range(16):
            filled_df = fill_missing_data(digital_events_df_small, bit_number=i)
            ax.plot(
                filled_df["TimeStamps"], filled_df[f"Bit{i}"] + i, label=f"Bit{i}"
            )  # Offset each bit for stacking

        ax.set_title("All 16 Bits Distribution Over Time")
        ax.set_xlabel("Timestamp")
        ax.set_ylabel("Bit Value")
        ax.set_yticks(range(16))
        ax.set_yticklabels([f"Bit{i}" for i in range(16)])
        ax.grid(True)
        ax.legend(loc="upper right")

        if save_path is not None:
            plt.savefig(save_path)

        if ax is None:
            plt.close()
