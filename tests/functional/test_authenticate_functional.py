import pytest

from app.exceptions.authentication import AuthenticationError
from app.pesu import PESUAcademy

# The live tests log in through the live_authenticate fixture (tests/conftest.py), which reads the TEST_* credentials
# itself: a credential held or passed here would be printed in the traceback of a failure inside the service.


@pytest.fixture
def pesu_academy():
    return PESUAcademy()


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_authenticate_success_username_email(live_authenticate):
    result = await live_authenticate("TEST_EMAIL", profile=False)

    assert result["status"] is True
    assert "Login successful" in result["message"]
    assert "profile" not in result


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_authenticate_success_username_prn(live_authenticate):
    result = await live_authenticate("TEST_PRN", profile=False)

    assert result["status"] is True
    assert "Login successful" in result["message"]
    assert "profile" not in result


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_authenticate_success_username_mobile(live_authenticate):
    result = await live_authenticate("TEST_MOBILE", profile=False)

    assert result["status"] is True
    assert "Login successful" in result["message"]
    assert "profile" not in result


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_authenticate_success_username_srn(live_authenticate):
    result = await live_authenticate("TEST_SRN", profile=False)

    assert result["status"] is True
    assert "profile" not in result


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_authenticate_with_specific_profile_fields(live_authenticate, check_live_fields, specific_profile_fields):
    fields = specific_profile_fields
    result = await live_authenticate("TEST_EMAIL", profile=True, fields=fields)

    assert result["status"] is True
    assert "Login successful" in result["message"]
    check_live_fields(result["profile"], fields)


@pytest.mark.secret_required
@pytest.mark.asyncio
async def test_authenticate_with_all_profile_fields(live_authenticate, check_live_profile):
    result = await live_authenticate("TEST_EMAIL", profile=True)

    assert result["status"] is True
    assert "Login successful" in result["message"]
    check_live_profile(result["profile"])


@pytest.mark.asyncio
async def test_authenticate_invalid_credentials(pesu_academy: PESUAcademy):
    # Invented credentials, so the service's frames may hold them
    with pytest.raises(AuthenticationError) as exc_info:
        await pesu_academy.authenticate("INVALID_USER", "wrongpass", profile=True, fields=None)

    assert exc_info.value.status_code == 401
    assert "Invalid username or password" in exc_info.value.message
