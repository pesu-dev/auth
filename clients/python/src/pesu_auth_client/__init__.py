"""Python client for pesu-auth, the API that signs in PES University students."""

from pesu_auth_client._client import AsyncPesuAuth, LoginWithProfile, PesuAuth
from pesu_auth_client._errors import (
    InvalidCredentialsError,
    InvalidRequestError,
    PesuAuthConnectionError,
    PesuAuthError,
    RateLimitedError,
    UnavailableError,
    UpstreamError,
)
from pesu_auth_client._models import Health, Login, Profile, ProfileField

__all__ = [
    "AsyncPesuAuth",
    "Health",
    "InvalidCredentialsError",
    "InvalidRequestError",
    "Login",
    "LoginWithProfile",
    "PesuAuth",
    "PesuAuthConnectionError",
    "PesuAuthError",
    "Profile",
    "ProfileField",
    "RateLimitedError",
    "UnavailableError",
    "UpstreamError",
]
