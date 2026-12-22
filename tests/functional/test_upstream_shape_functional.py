import os

import pytest


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_pesu_responses_have_the_shape_of_the_payloads(check_upstream_shape):
    # One real login with a profile. The check reduces PESU's responses to their shapes before it prints or asserts
    # anything, so its notes and its failure message are key paths and type names only (see tests/conftest.py)
    prn = os.getenv("TEST_PRN")
    password = os.getenv("TEST_PASSWORD")
    assert prn is not None, "TEST_PRN environment variable not set"
    assert password is not None, "TEST_PASSWORD environment variable not set"

    await check_upstream_shape(prn, password)
