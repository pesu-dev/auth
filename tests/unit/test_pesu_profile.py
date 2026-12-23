"""Tests for the profile PESUAcademy builds from PESU Academy's responses: each field, as sent or null."""

import pytest
from pydantic.alias_generators import to_snake

from app.exceptions.authentication import (
    ProfileParseError,
)
from app.metrics.collector import (
    PROFILE_FIELD_FILTERING,
    PROFILE_PARSE_ERRORS,
)
from app.models import ProfileModel
from app.pesu import PESUAcademy


async def _profile_for(pesu, upstream, make_response, login_payload, profile_payload):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]
    result = await pesu.authenticate("user", "pass", profile=True)
    return result["profile"]


@pytest.mark.asyncio
async def test_profile_is_built_from_the_profile_response(
    pesu, upstream, make_response, login_payload, profile_payload, full_profile, collector
):
    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile == full_profile
    # And it is something the response model accepts
    ProfileModel.model_validate(profile)
    # A response with every field in place reports nothing missing or unreadable
    assert list(collector.snapshot().samples(PROFILE_PARSE_ERRORS.name)) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "student_info",
    [
        None,
        {},
        {"UserId": None, "Unknown": "x"},
        # Not one usable value: every field null is no student at all, not a profile of nulls
        {"LoginId": {"x": 1}, "SRN": ["PES2UG25CS001"], "NameAsInSSLC": {"x": 1}},
    ],
)
async def test_a_profile_without_student_info_is_a_parse_error(
    pesu, upstream, make_response, login_payload, profile_payload, collector, caplog, student_info
):
    """STUDENT_INFO is where most of the profile comes from; nothing else stands in for it."""
    if student_info is None:
        del profile_payload["STUDENT_INFO"]
    else:
        profile_payload["STUDENT_INFO"] = student_info
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    # STUDENT_PHOTO and the login response still describe the student, and are not used instead
    with caplog.at_level("WARNING"), pytest.raises(ProfileParseError):
        await pesu.authenticate("user", "pass", profile=True)

    # The log says why, though the failure has no location
    assert "STUDENT_INFO holds no student data" in caplog.text
    assert collector.snapshot().value(PROFILE_PARSE_ERRORS.name, reason="response_structure") == 1.0


@pytest.mark.asyncio
async def test_nothing_stands_in_for_a_value_student_info_lacks(
    pesu, upstream, make_response, login_payload, profile_payload
):
    """The login response and STUDENT_PHOTO carry many of the same details; none fills a gap."""
    for key in (
        "LoginId",
        "SRN",
        "NameAsInSSLC",
        "FirstName",
        "Email",
        "Mobile",
        "ProgramAbbreviation",
        "ClassName",
        "SectionName",
        "DateOfBirth",
    ):
        profile_payload["STUDENT_INFO"][key] = None
    # Every other source still has a value for each of them
    profile_payload["STUDENT_PHOTO"].update(
        loginId="PES2UG25CS001", nameAsInSSLC="JOHN DOE", email="photo@example.com", mobile="5554443332"
    )

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    for field in (
        "prn",
        "srn",
        "name",
        "firstName",
        "email",
        "mobile",
        "program",
        "semester",
        "section",
        "dateOfBirth",
    ):
        assert profile[field] is None, field
    # What STUDENT_INFO still has is unaffected
    assert (profile["lastName"], profile["branchShortCode"]) == ("DOE", "CSE")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        b"<html>not json</html>",
        b'{"MESSAGE": "SUCCESS_Record found Successfully"}',
        # PESU sends {} for an empty block; with every field optional it must not pass as a student
        b'{"MESSAGE": "SUCCESS_Record found Successfully", "STUDENT_INFO": {}, "STUDENT_PHOTO": {}}',
        b'{"MESSAGE": "SUCCESS_Record found Successfully", "STUDENT_INFO": {"SomethingNew": "x"}}',
        b'{"MESSAGE": "SUCCESS_Record found Successfully", "STUDENT_INFO": {"SRN": null, "Email": "  "}}',
        # Not PESU's error envelope: a status of 200 is not an error
        b'{"status": 200, "message": "OK"}',
    ],
    ids=["not json", "no student", "empty blocks", "unknown keys only", "only empty values", "status 200"],
)
async def test_an_unexpected_profile_response_is_a_parse_error(
    pesu, upstream, make_response, login_payload, collector, body
):
    upstream.side_effect = [make_response(json=login_payload), make_response(content=body)]

    with pytest.raises(ProfileParseError) as exc_info:
        await pesu.authenticate("user", "pass", profile=True)

    assert exc_info.value.status_code == 422
    assert exc_info.value.__cause__ is None
    assert collector.snapshot().value(PROFILE_PARSE_ERRORS.name, reason="response_structure") == 1.0


@pytest.mark.asyncio
async def test_without_the_full_name_the_name_is_null(pesu, upstream, make_response, login_payload, profile_payload):
    """The login's name is the first name only, so it is not passed off as the full name."""
    profile_payload["STUDENT_INFO"]["NameAsInSSLC"] = None
    profile_payload["STUDENT_PHOTO"]["nameAsInSSLC"] = None

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile["name"] is None
    assert profile["firstName"] == "JOHN"


@pytest.mark.asyncio
async def test_a_student_without_a_class_has_no_semester_or_section(
    pesu, upstream, make_response, login_payload, profile_payload
):
    """What a graduated student looks like: no class, no section, no program or branch either."""
    profile_payload["STUDENT_INFO"].update(ClassName=None, SectionName=None, ProgramAbbreviation=None, Branch=None)

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    for field in ("semester", "section", "program", "branch"):
        assert profile[field] is None


@pytest.mark.asyncio
async def test_class_and_section_do_not_need_the_login_response(
    pesu, upstream, make_response, login_payload, profile_payload
):
    """STUDENT_INFO is their source, so the login response having none changes nothing."""
    login_payload["mobileJsonObject"].update(className=None, sectionName=None)
    profile_payload["STUDENT_INFO"].update(ClassName="Sem-6", SectionName="Section A")

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile["semester"] == "Sem-6"
    assert profile["section"] == "Section A"


@pytest.mark.asyncio
@pytest.mark.parametrize("class_name", ["Sem-8", "Minor Course (Even Sem)"])
async def test_the_semester_is_the_class_name_as_sent(
    pesu, upstream, make_response, login_payload, profile_payload, class_name
):
    """Not parsed: whatever PESU sends as STUDENT_INFO's ClassName is the semester."""
    profile_payload["STUDENT_INFO"]["ClassName"] = class_name
    login_payload["mobileJsonObject"]["className"] = "Sem-1"

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile["semester"] == class_name


@pytest.mark.asyncio
@pytest.mark.parametrize("class_name", ["", "   ", None])
async def test_a_blank_class_name_has_no_semester(
    pesu, upstream, make_response, login_payload, profile_payload, class_name
):
    profile_payload["STUDENT_INFO"]["ClassName"] = class_name

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile["semester"] is None


@pytest.mark.asyncio
async def test_na_is_returned_as_sent(pesu, upstream, make_response, login_payload, profile_payload, collector):
    """PESU's mobile API marks a missing value with null or "", never "NA", so "NA" is text like any other.

    The web portal printed "NA" for a value it did not have; the mobile API does not. In a field this
    service reads, "NA" would be real text: PESU stores names in capitals, so a student surnamed Na is "NA".
    """
    profile_payload["STUDENT_INFO"].update(LastName="NA", ClassName="NA", SectionName=" NA ")

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert (profile["lastName"], profile["semester"], profile["section"]) == ("NA", "NA", "NA")
    # Text PESU sent: neither missing nor of an unexpected shape
    assert list(collector.snapshot().samples(PROFILE_PARSE_ERRORS.name)) == []


@pytest.mark.asyncio
async def test_blank_values_are_treated_as_missing(pesu, upstream, make_response, login_payload, profile_payload):
    profile_payload["STUDENT_INFO"].update(Email="", Mobile="  ")

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    # Null rather than empty strings
    assert profile["email"] is None
    assert profile["mobile"] is None


@pytest.mark.asyncio
async def test_a_numeric_mobile_number_is_returned_as_text(
    pesu, upstream, make_response, login_payload, profile_payload
):
    profile_payload["STUDENT_INFO"]["Mobile"] = 9998887776

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    # A number upstream is still a string here, as the model requires
    assert profile["mobile"] == "9998887776"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("login_id", "srn"),
    [
        ("PES2202500001", "PES2UG25CS001"),  # a student whose PRN and SRN differ
        ("PES1201800001", "PES1201800001"),  # an older student, whose SRN is their PRN
        ("PES2UG25CS001", "PES2202500001"),  # swapped: still returned as PESU labels them
    ],
)
async def test_the_prn_and_srn_are_student_infos_login_id_and_srn(
    pesu, upstream, make_response, login_payload, profile_payload, login_id, srn
):
    """No format check and no other block: PESU labels these, so they are returned as labelled."""
    profile_payload["STUDENT_INFO"].update(LoginId=login_id, SRN=srn)
    # The other places PESU puts an ID hold something else, and are not used
    login_payload["mobileJsonObject"]["loginId"] = "PES9209900009"
    profile_payload["USER_ROLE"]["LoginId"] = "PES9209900009"
    profile_payload["STUDENT_PHOTO"]["loginId"] = "PES9UG99CS009"

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert (profile["prn"], profile["srn"]) == (login_id, srn)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("institute", "campus_code"),
    [("PES University (Ring Road)", 1), ("PES University (Electronic City)", 2)],
)
async def test_the_campus_is_the_institute_name_and_the_code_is_mapped_from_it(
    pesu, upstream, make_response, login_payload, profile_payload, collector, institute, campus_code
):
    profile_payload["STUDENT_PHOTO"]["instituteName"] = institute
    # Not read from the IDs: a campus digit that disagrees changes nothing
    profile_payload["STUDENT_INFO"].update(LoginId="PES9202500001", SRN="PES9UG25CS001")

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert (profile["campusCode"], profile["campus"]) == (campus_code, institute)
    assert list(collector.snapshot().samples(PROFILE_PARSE_ERRORS.name)) == []


@pytest.mark.asyncio
async def test_no_ids_means_null_ids(pesu, upstream, make_response, login_payload, profile_payload):
    profile_payload["STUDENT_INFO"].update(LoginId=None, SRN=None)

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert (profile["prn"], profile["srn"]) == (None, None)
    # The campus does not come from the IDs
    assert (profile["campusCode"], profile["campus"]) == (2, "PES University (Electronic City)")


@pytest.mark.asyncio
async def test_an_unknown_campus_name_is_returned_and_counted(
    pesu, upstream, make_response, login_payload, profile_payload, collector, caplog
):
    profile_payload["STUDENT_PHOTO"]["instituteName"] = "PES University (Hanumanthanagar)"

    with caplog.at_level("WARNING"):
        profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    # The name is still PESU's answer; only the code, which this service maps, is unknown
    assert profile["campus"] == "PES University (Hanumanthanagar)"
    assert profile["campusCode"] is None
    assert collector.snapshot().value(PROFILE_PARSE_ERRORS.name, reason="unknown_campus_code") == 1.0
    assert "Unknown campus name: 'PES University (Hanumanthanagar)'" in caplog.text


@pytest.mark.asyncio
async def test_an_unknown_campus_name_cannot_add_lines_to_the_log(
    pesu, upstream, make_response, login_payload, profile_payload, caplog
):
    profile_payload["STUDENT_PHOTO"]["instituteName"] = "New Campus\nERROR - forged line"

    with caplog.at_level("WARNING"):
        await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert "New Campus\\nERROR - forged line" in caplog.text
    assert not [line for line in caplog.text.splitlines() if line.startswith("ERROR - forged line")]


@pytest.mark.asyncio
@pytest.mark.parametrize("program", ["B.Tech.", "M.Tech", "MCA", "B.Sc.(Hons)"])
async def test_the_program_is_returned_as_pesu_writes_it(
    pesu, upstream, make_response, login_payload, profile_payload, collector, program
):
    """No expansion: a full name would be our guess, and a wrong guess would be served as fact."""
    profile_payload["STUDENT_INFO"]["ProgramAbbreviation"] = program

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile["program"] == program
    assert list(collector.snapshot().samples(PROFILE_PARSE_ERRORS.name)) == []


@pytest.mark.asyncio
async def test_field_filtering(pesu, upstream, make_response, login_payload, profile_payload):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    fields = ["dateOfBirth", "name", "mobile", "campus", "gender", "middleName", "branchShortCode"]
    result = await pesu.authenticate("user", "pass", profile=True, fields=fields)

    assert result["profile"] == {
        "name": "JOHN DOE",
        "mobile": "9876543210",
        "campus": "PES University (Electronic City)",
        "middleName": None,
        "branchShortCode": "CSE",
        "gender": "Male",
        "dateOfBirth": "2005-01-01",
    }
    # In the documented order, whatever order they were asked for in
    assert list(result["profile"]) == [field for field in PESUAcademy.DEFAULT_FIELDS if field in fields]


@pytest.mark.asyncio
async def test_a_requested_field_upstream_does_not_have_is_none(
    pesu, upstream, make_response, login_payload, profile_payload
):
    profile_payload["STUDENT_INFO"]["ClassName"] = None
    profile_payload["STUDENT_PHOTO"]["gender"] = ""
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    result = await pesu.authenticate(
        "user", "pass", profile=True, fields=["semester", "srn", "middleName", "gender", "campus"]
    )

    # Requested, so present; no value, so None
    assert result["profile"] == {
        "srn": "PES2UG25CS001",
        "semester": None,
        "campus": "PES University (Electronic City)",
        "middleName": None,
        "gender": None,
    }


@pytest.mark.asyncio
async def test_an_unparseable_profile_logs_where_not_what(
    pesu, upstream, make_response, login_payload, profile_payload, secrets, caplog
):
    profile_payload["STUDENT_PHOTO"] = ["FATHERNAMESECRET"]
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    with caplog.at_level("DEBUG"), pytest.raises(ProfileParseError) as exc_info:
        await pesu.authenticate("user", "pass", profile=True)

    assert "STUDENT_PHOTO" in caplog.text
    for secret in secrets:
        assert secret not in caplog.text
        assert secret not in str(exc_info.value)


def test_the_models_work_without_a_context_to_record_into():
    """Parsed directly, outside PESUAcademy, a value of an unexpected shape is still null; nothing records it."""
    from app.models.upstream import StudentInfo

    assert StudentInfo.model_validate({"SRN": {"unexpected": True}}).srn is None


@pytest.mark.asyncio
async def test_extra_upstream_fields_are_ignored(
    pesu, upstream, make_response, login_payload, profile_payload, full_profile
):
    """PESU adding a field, or a whole block, changes neither the parsing nor the profile."""
    login_payload["mobileJsonObject"]["someNewField"] = {"nested": [1, 2, 3]}
    profile_payload["STUDENT_INFO"]["AnotherNewField"] = "value"
    profile_payload["BRAND_NEW_BLOCK"] = {}

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile == full_profile


@pytest.mark.asyncio
async def test_a_block_that_is_not_an_object_is_a_parse_error(
    pesu, upstream, make_response, login_payload, profile_payload, collector
):
    profile_payload["STUDENT_INFO"] = ["PES2UG25CS001"]
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    with pytest.raises(ProfileParseError):
        await pesu.authenticate("user", "pass", profile=True)

    assert collector.snapshot().value(PROFILE_PARSE_ERRORS.name, reason="response_structure") == 1.0


@pytest.mark.asyncio
async def test_duplicate_requested_fields_are_returned_once(
    pesu, upstream, make_response, login_payload, profile_payload
):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    result = await pesu.authenticate("user", "pass", profile=True, fields=["name", "mobile", "name", "mobile"])

    assert result["profile"] == {"name": "JOHN DOE", "mobile": "9876543210"}


@pytest.mark.asyncio
async def test_fields_without_a_profile_are_ignored(pesu, login_ok):
    result = await pesu.authenticate("user", "pass", profile=False, fields=["name", "mobile", "dateOfBirth"])

    assert "profile" not in result
    login_ok.assert_awaited_once()


@pytest.mark.asyncio
async def test_personal_details_are_returned_when_requested(
    pesu, upstream, make_response, login_payload, profile_payload
):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    result = await pesu.authenticate("user", "pass", profile=True, fields=["name", "gender", "dateOfBirth"])

    assert result["profile"] == {
        "name": "JOHN DOE",
        "gender": "Male",
        # Midnight IST on 2005-01-01; read in UTC it would be 2004-12-31
        "dateOfBirth": "2005-01-01",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("timestamp", "login_value"),
    [
        (None, "01-01-2005"),  # the login's string in another format is not trusted
        (None, None),
        (10**18, None),  # out of range for a date
    ],
)
async def test_an_unusable_date_of_birth_is_null(
    pesu, upstream, make_response, login_payload, profile_payload, timestamp, login_value
):
    profile_payload["STUDENT_INFO"]["DateOfBirth"] = timestamp
    profile_payload["STUDENT_PHOTO"]["dateOfBirth"] = timestamp
    login_payload["mobileJsonObject"]["dateofBirth"] = login_value
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    result = await pesu.authenticate("user", "pass", profile=True, fields=["dateOfBirth"])

    assert result["profile"] == {"dateOfBirth": None}


@pytest.mark.asyncio
async def test_a_date_of_birth_before_1970(pesu, upstream, make_response, login_payload, profile_payload):
    profile_payload["STUDENT_INFO"]["DateOfBirth"] = -19800000  # midnight IST on 1970-01-01
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    result = await pesu.authenticate("user", "pass", profile=True, fields=["dateOfBirth"])

    assert result["profile"] == {"dateOfBirth": "1970-01-01"}


@pytest.mark.asyncio
async def test_the_branch_code_is_not_taken_from_the_login(
    pesu, upstream, make_response, login_payload, profile_payload
):
    """The login's "Branch:CSE" is not parsed: without BranchAbbreviation the code is null."""
    profile_payload["STUDENT_INFO"]["BranchAbbreviation"] = None
    login_payload["mobileJsonObject"]["branch"] = "Branch:ECE"
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    result = await pesu.authenticate("user", "pass", profile=True, fields=["branchShortCode"])

    assert result["profile"] == {"branchShortCode": None}


@pytest.mark.asyncio
async def test_without_student_photo_there_is_no_campus_or_gender(
    pesu, upstream, make_response, login_payload, profile_payload, collector, caplog
):
    del profile_payload["STUDENT_PHOTO"]
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    with caplog.at_level("WARNING"):
        result = await pesu.authenticate(
            "user", "pass", profile=True, fields=["campusCode", "campus", "gender", "dateOfBirth"]
        )

    # The date of birth is in STUDENT_INFO
    assert result["profile"] == {"campusCode": None, "campus": None, "gender": None, "dateOfBirth": "2005-01-01"}
    # Both of the block's fields were never sent
    assert collector.snapshot().value(PROFILE_PARSE_ERRORS.name, reason="missing_field") == 2.0
    assert "['STUDENT_PHOTO.instituteName', 'STUDENT_PHOTO.gender']" in caplog.text


def test_the_default_fields_are_every_field():
    from typing import get_args

    from app.models.profile import ProfileField

    assert PESUAcademy.DEFAULT_FIELDS == list(get_args(ProfileField))


@pytest.mark.asyncio
async def test_the_labelled_srn_is_trusted_as_sent(pesu, upstream, make_response, login_payload, profile_payload):
    """STUDENT_INFO.SRN is the one field PESU labels as the SRN, so an unfamiliar shape is not discarded."""
    profile_payload["STUDENT_INFO"]["SRN"] = "PES2UG25CSE001"

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile["srn"] == "PES2UG25CSE001"


@pytest.mark.asyncio
@pytest.mark.parametrize("block", ["USER_ROLE", "STUDENT_SEMESTERS", "STUDENT_CGPA_DETAILS", "PLACEMENT_DETAILS"])
@pytest.mark.parametrize("value", [None, {}, [], "garbage", {"LoginId": 12345}])
async def test_blocks_that_are_not_read_cannot_break_a_profile(
    pesu, upstream, make_response, login_payload, profile_payload, block, value, full_profile
):
    """Only STUDENT_INFO and STUDENT_PHOTO are read; whatever shape the rest take, the profile is the same."""
    profile_payload[block] = value

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile == full_profile


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("block", "key", "value", "fields"),
    [
        ("STUDENT_INFO", "LoginId", {"unexpected": True}, ["prn"]),
        ("STUDENT_INFO", "SRN", {"unexpected": True}, ["srn"]),
        ("STUDENT_INFO", "NameAsInSSLC", ["JOHN"], ["name"]),
        ("STUDENT_INFO", "ProgramAbbreviation", {"unexpected": True}, ["program"]),
        ("STUDENT_INFO", "Branch", {"unexpected": True}, ["branch"]),
        ("STUDENT_INFO", "ClassName", ["Sem-4"], ["semester"]),
        ("STUDENT_INFO", "SectionName", {"unexpected": True}, ["section"]),
        ("STUDENT_INFO", "Email", ["a@b.c"], ["email"]),
        ("STUDENT_INFO", "Mobile", {"unexpected": True}, ["mobile"]),
        ("STUDENT_PHOTO", "instituteName", {"unexpected": True}, ["campusCode", "campus"]),
        ("STUDENT_INFO", "FirstName", {"unexpected": True}, ["firstName"]),
        ("STUDENT_INFO", "MiddleName", ["x"], ["middleName"]),
        ("STUDENT_INFO", "LastName", {"unexpected": True}, ["lastName"]),
        ("STUDENT_INFO", "BranchAbbreviation", [], ["branchShortCode"]),
        ("STUDENT_PHOTO", "gender", ["Male"], ["gender"]),
        ("STUDENT_INFO", "DateOfBirth", "2005-01-01", ["dateOfBirth"]),
    ],
)
async def test_a_field_of_an_unexpected_shape_is_null(
    pesu,
    upstream,
    make_response,
    login_payload,
    profile_payload,
    caplog,
    collector,
    full_profile,
    block,
    key,
    value,
    fields,
):
    """Every field is treated the same: only that field is null, and the rest of the profile still comes back."""
    profile_payload[block][key] = value

    with caplog.at_level("WARNING"):
        profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile == {**full_profile, **dict.fromkeys(fields)}
    # Counted, and the field is named in the log, but never its value
    snapshot = collector.snapshot()
    assert snapshot.value(PROFILE_PARSE_ERRORS.name, reason="unexpected_value") == 1.0
    assert snapshot.value(PROFILE_PARSE_ERRORS.name, reason="missing_field") == 0.0
    assert f"Profile fields left null (unexpected_value) for user=user: ['{block}.{key}']" in caplog.text
    assert "unexpected': True" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("block", "key", "fields"),
    [
        ("STUDENT_INFO", "SRN", ["srn"]),
        ("STUDENT_INFO", "ClassName", ["semester"]),
        ("STUDENT_INFO", "DateOfBirth", ["dateOfBirth"]),
        ("STUDENT_PHOTO", "instituteName", ["campusCode", "campus"]),
        ("STUDENT_PHOTO", "gender", ["gender"]),
    ],
)
async def test_a_field_pesu_does_not_send_is_null_and_counted(
    pesu, upstream, make_response, login_payload, profile_payload, caplog, collector, full_profile, block, key, fields
):
    """To the caller it is null, as for a student with no value; to us it is PESU's API changing."""
    del profile_payload[block][key]

    with caplog.at_level("WARNING"):
        profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert profile == {**full_profile, **dict.fromkeys(fields)}
    snapshot = collector.snapshot()
    assert snapshot.value(PROFILE_PARSE_ERRORS.name, reason="missing_field") == 1.0
    assert snapshot.value(PROFILE_PARSE_ERRORS.name, reason="unexpected_value") == 0.0
    assert f"Profile fields left null (missing_field) for user=user: ['{block}.{key}']" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [None, "", "   "])
async def test_a_field_sent_without_a_value_is_null_but_not_counted(
    pesu, upstream, make_response, login_payload, profile_payload, collector, empty
):
    """PESU sending a key with no value is PESU having no value for this student, not a change to its API."""
    # A student with no SRN, no class and no recorded gender
    profile_payload["STUDENT_INFO"].update(SRN=empty, ClassName=empty, SectionName=empty)
    profile_payload["STUDENT_PHOTO"]["gender"] = empty

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert (profile["srn"], profile["semester"], profile["section"], profile["gender"]) == (None, None, None, None)
    # The PRN is unaffected
    assert profile["prn"] == "PES2202500001"
    assert list(collector.snapshot().samples(PROFILE_PARSE_ERRORS.name)) == []


@pytest.mark.asyncio
async def test_a_login_date_of_birth_of_an_unexpected_shape_does_not_fail_the_login(
    pesu, upstream, make_response, login_payload, profile_payload
):
    login_payload["mobileJsonObject"]["dateofBirth"] = ["2005-01-01"]

    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    # STUDENT_INFO's timestamp still gives the date of birth
    assert profile["dateOfBirth"] == "2005-01-01"


@pytest.mark.asyncio
async def test_blood_group_is_never_returned(pesu, upstream, make_response, login_payload, profile_payload):
    """PESU sends a blood group; it is not authentication data, so it is not read at all."""
    profile = await _profile_for(pesu, upstream, make_response, login_payload, profile_payload)

    assert "bloodGroup" not in profile
    assert "BLOODGROUPSECRET" not in str(profile)


def test_every_profile_field_has_a_test_variable(profile_variables):
    """Every field has a TEST_* variable, so the live tests compare each one with the test account's value."""
    assert list(profile_variables) == PESUAcademy.DEFAULT_FIELDS


def test_each_test_variable_is_named_after_its_field(profile_variables):
    """The variable for branchShortCode is TEST_BRANCH_SHORT_CODE, so none ever needs looking up."""
    assert profile_variables == {field: f"TEST_{to_snake(field).upper()}" for field in profile_variables}


def test_an_empty_test_variable_expects_null(monkeypatch, request, profile_variables):
    """A TEST_* variable left empty stands for a field the account has no value for, so the live tests expect null."""
    for variable in profile_variables.values():
        monkeypatch.setenv(variable, "1")
    monkeypatch.setenv(profile_variables["middleName"], "")
    monkeypatch.setenv(profile_variables["campusCode"], "")

    expected = request.getfixturevalue("expected_profile")

    assert expected["middleName"] is None
    assert expected["campusCode"] is None
    assert expected["name"] == "1"


def test_an_unset_test_variable_is_an_error(monkeypatch, request, profile_variables):
    """Only an empty variable means null: one missing from the environment is a mistake, and says which."""
    for variable in profile_variables.values():
        monkeypatch.setenv(variable, "1")
    monkeypatch.delenv(profile_variables["middleName"])

    with pytest.raises(AssertionError, match="TEST_MIDDLE_NAME environment variable not set"):
        request.getfixturevalue("expected_profile")


@pytest.mark.asyncio
async def test_field_filtering_reordered(pesu, upstream, make_response, login_payload, profile_payload, collector):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    fields = list(reversed(PESUAcademy.DEFAULT_FIELDS))
    await pesu.authenticate("user", "pass", profile=True, fields=fields)

    snapshot = collector.snapshot()
    assert snapshot.value(PROFILE_FIELD_FILTERING.name, enabled="false") == 1.0


@pytest.mark.asyncio
async def test_real_subset_records(pesu, upstream, make_response, login_payload, profile_payload, collector):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    fields = ["name", "email", "srn"]
    await pesu.authenticate("user", "pass", profile=True, fields=fields)

    snapshot = collector.snapshot()
    assert snapshot.value(PROFILE_FIELD_FILTERING.name, enabled="true") == 1.0
