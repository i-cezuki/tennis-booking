import pytest
from src.schedule import is_active_hour


@pytest.mark.parametrize('hour,expected', [(0, True), (1, False), (2, False),
                                          (3, False), (4, True), (7, True), (23, True)])
def test_window_crosses_midnight_and_excludes_01_to_04(hour, expected):
    assert is_active_hour(hour) is expected
