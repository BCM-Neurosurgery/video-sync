"""Integer array checks shared by videojson, nev and clock_fit."""

import numpy as np

INT64_MAX = np.iinfo(np.int64).max


def as_int64(values, name) -> np.ndarray:
    """Return integer values as an int64 array; reject floats and values beyond int64."""
    array = np.asarray(values)
    if array.dtype.kind not in 'iu':
        raise ValueError(f'{name} must be integers')
    if array.size and array.max() > INT64_MAX:
        raise ValueError(f'{name} exceeds the int64 range')
    return array.astype('int64')
