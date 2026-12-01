"""Tests for pyvideosync.camera_clock.nev_serials."""

import pytest

from pyvideosync.camera_clock import read_nev_serial_events


def serial_packets(serial, first_tick):
    return [(first_tick + 3 * i, 129, (serial >> (7 * i)) & 127) for i in range(5)]


def test_decoder_keeps_complete_serials_and_their_first_byte_tick(write_nev):
    packets = serial_packets(78107955, 1000) + [(1013, 1, 65535)]
    packets += serial_packets(78107956, 2000)[:3] + [(2013, 1, 65535)]                   # incomplete
    packets += serial_packets(78107957, 3000) + [(3013, 129, 0), (3014, 1, 65535)]     # six bytes
    packets += serial_packets(78107958, 4000)
    events = read_nev_serial_events(write_nev(packets), 30000)
    assert events.to_dict('records') == [dict(serial=78107955, br_tick=1000), dict(serial=78107958, br_tick=4000)]


def test_decoder_carries_a_serial_across_read_blocks(write_nev):
    packets = [(i, 1, 65535) for i in range(16382)] + serial_packets(500, 20000)
    assert read_nev_serial_events(write_nev(packets), 30000).br_tick.tolist() == [20000]


def test_decoder_rejects_resets_invalid_bytes_and_truncation(write_nev):
    with pytest.raises(ValueError, match='reset'):
        read_nev_serial_events(write_nev([(100, 1, 0), (99, 1, 0)]), 30000)
    with pytest.raises(ValueError, match='7-bit'):
        read_nev_serial_events(write_nev([(100 + i, 129, 128) for i in range(5)]), 30000)
    path = write_nev(serial_packets(500, 100))
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match='truncated'):
        read_nev_serial_events(path, 30000)


def test_decoder_rejects_other_file_specs_and_tick_rates(write_nev):
    with pytest.raises(ValueError, match='FileSpec'):
        read_nev_serial_events(write_nev(serial_packets(500, 100), file_spec=(2, 3)), 30000)
    with pytest.raises(ValueError, match='tick rate'):
        read_nev_serial_events(write_nev(serial_packets(500, 100)), 2000)
