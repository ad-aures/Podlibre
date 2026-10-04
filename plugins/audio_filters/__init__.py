"""Audio filters: noise, dynamics and level.

The processing is in `filters` and the measurement in `loudness`, neither of
which imports anything from Podlibre -- so both are tested against signals
whose answer is known, with no application around them.
"""
