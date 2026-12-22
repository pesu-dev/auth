import pytest


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_pesu_responses_have_the_shape_of_the_payloads(check_upstream_shape):
    # One real login with a profile, as TEST_PRN with TEST_PASSWORD. The check keeps the credentials and PESU's
    # responses out of every frame still running when it prints or fails, so its output is key paths, type names,
    # statuses and error classes only (see check_upstream_shape in tests/conftest.py)
    await check_upstream_shape()
