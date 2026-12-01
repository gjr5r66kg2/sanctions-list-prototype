#!/usr/bin/env python3
import json
import re
from json import JSONDecoder
from collections import Counter
from datetime import datetime
from pathlib import Path

from lxml import etree


ROOT = Path(__file__).resolve().parent
CURRENT_DATA = ROOT / "sdn-data.js"
UK_XML = Path("/tmp/UK-Sanctions-List.xml")
UN_XML = Path("/tmp/un-consolidated.xml")
OFAC_XML = Path("/Users/sunjie/Downloads/SDN_ENHANCED.XML")
EU_XML = Path("/Users/sunjie/Downloads/20261127-FULL(xsd).xml")
UK_SOURCE = "UK Sanctions List XML"
UN_SOURCE = "UN Security Council Consolidated List XML"
UK_SOURCE_URL = "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.xml"
UN_SOURCE_URL = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"
DEFAULT_GROUPS = ["TFL_GROUP", "SFT_GROUP"]


def text(node):
    if node is None:
        return ""
    return re.sub(r"\s+", " ", " ".join(node.itertext())).strip()


def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def add_detail(details, detail_type, value):
    value = clean(value)
    if not value:
        return
    if any(detail["type"] == detail_type and detail["content"] == value for detail in details):
        return
    details.append({"type": detail_type, "content": value})


def parse_date(value):
    value = clean(value)
    for pattern in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, pattern).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return value


def load_current_records():
    content = CURRENT_DATA.read_text(encoding="utf-8")
    match = re.search(r"window\.SDN_RECORDS\s*=\s*", content)
    if not match:
        raise ValueError("Could not locate SDN_RECORDS in the current data file")
    records, _ = JSONDecoder().raw_decode(content[match.end():])
    kept_sources = {"OFAC SDN Enhanced XML", "EU Sanctions List XML"}
    records = [record for record in records if record.get("source") in kept_sources]
    seen = set()
    unique_records = []
    for record in records:
        key = (record["source"], record["id"])
        if key in seen:
            continue
        seen.add(key)
        unique_records.append(record)
    return unique_records


def load_current_snapshot():
    content = CURRENT_DATA.read_text(encoding="utf-8")
    match = re.search(r'window\.SDN_SNAPSHOT_DATE\s*=\s*"([^"]+)"', content)
    return match.group(1) if match else ""


def official_source_dates():
    dates = []
    if OFAC_XML.exists():
        head = OFAC_XML.open(encoding="utf-8", errors="ignore").read(4096)
        match = re.search(r"<(?:[A-Za-z0-9]+:)?dataAsOf>([^<]+)", head)
        if match:
            dates.append(match.group(1)[:10])
    if EU_XML.exists():
        head = EU_XML.open(encoding="utf-8", errors="ignore").read(4096)
        match = re.search(r'generationDate="([^"]+)"', head)
        if match:
            dates.append(match.group(1)[:10])
    return dates


def make_record(record_id, name, source, source_url, effective_date, details):
    if not name:
        return None
    details.sort(key=lambda detail: (detail["type"].lower(), detail["content"].lower()))
    return {
        "id": record_id,
        "name": name,
        "source": source,
        "sourceUrl": source_url,
        "status": "生效",
        "effectiveDate": effective_date,
        "expirationDate": "",
        "groups": list(DEFAULT_GROUPS),
        "details": details,
    }


def parse_name_value(name):
    return clean(" ".join(part for part in [
        name.findtext("Name1"),
        name.findtext("Name2"),
        name.findtext("Name3"),
        name.findtext("Name4"),
        name.findtext("Name5"),
        name.findtext("Name6"),
    ] if clean(part)))


def parse_primary_name(names):
    entries = [(clean(name.findtext("NameType")), parse_name_value(name)) for name in names]
    primary = next((value for name_type, value in entries if name_type.lower() == "primary name" and value), "")
    return primary or next((value for _, value in entries if value), "")


def parse_uk_details(designation):
    details = []
    simple_fields = [
        ("RegimeName", "Regime Name"),
        ("IndividualEntityShip", "Individual / Entity / Ship"),
        ("DesignationSource", "Designation Source"),
        ("SanctionsImposed", "Sanctions Imposed"),
        ("UNReferenceNumber", "UN Reference Number"),
        ("OFSIGroupID", "OFSI Group ID"),
        ("UKStatementofReasons", "UK Statement of Reasons"),
        ("OtherInformation", "Other Information"),
    ]
    for tag, label in simple_fields:
        add_detail(details, label, designation.findtext(tag))

    primary_name = parse_primary_name(designation.findall("Names/Name"))
    for name in designation.findall("Names/Name"):
        value = parse_name_value(name)
        name_type = clean(name.findtext("NameType")).lower()
        if value and value != primary_name and name_type in {"alias", "primary name alias", "known as"}:
            add_detail(details, "a.k.a.", value)

    for name in designation.findall("NonLatinNames/NonLatinName/NameNonLatinScript"):
        add_detail(details, "a.k.a.", text(name))

    for address in designation.findall("Addresses/Address"):
        lines = []
        for index in range(1, 7):
            value = clean(address.findtext(f"AddressLine{index}"))
            if value:
                lines.append(value)
        add_detail(details, "address", ", ".join(lines))
        add_detail(details, "country", address.findtext("AddressCountry"))

    for container, label in [
        ("PhoneNumbers/PhoneNumber", "Phone Number"),
        ("EmailAddresses/EmailAddress", "Email Address"),
        ("Websites/Website", "Website"),
        ("Titles/Title", "Title"),
    ]:
        for node in designation.findall(container):
            add_detail(details, label, text(node))

    individual = designation.find("IndividualDetails/Individual")
    if individual is not None:
        for date_of_birth in individual.findall("DOBs/DOB"):
            add_detail(details, "Date of Birth", text(date_of_birth))
        for passport in individual.findall("PassportDetails/Passport"):
            parts = [
                text(passport.find("PassportNumber")),
                text(passport.find("PassportAdditionalInformation")),
            ]
            add_detail(details, "National passport", " - ".join(part for part in parts if part))
        for nationality in individual.findall("Nationalities/Nationality"):
            add_detail(details, "country", text(nationality))
        for identifier in individual.findall("NationalIdentifierDetails/NationalIdentifier"):
            add_detail(details, "National Identifier Number", identifier.findtext("NationalIdentifierNumber"))
            add_detail(details, "National Identifier Additional Information", identifier.findtext("NationalIdentifierAdditionalInformation"))
        for gender in individual.findall("Genders/Gender"):
            add_detail(details, "Gender", text(gender))
        for position in individual.findall("Positions/Position"):
            add_detail(details, "Position", text(position))
        for location in individual.findall("BirthDetails/Location"):
            add_detail(details, "Birth Place", location.findtext("TownOfBirth"))
            add_detail(details, "country", location.findtext("CountryOfBirth"))

    for entity_type in designation.findall("EntityDetails/Entity/TypeOfEntities/TypeOfEntity"):
        add_detail(details, "Type of Entity", text(entity_type))

    for leaf in designation.findall("ShipDetails//*"):
        if len(leaf) == 0 and text(leaf):
            label = re.sub(r"(?<!^)(?=[A-Z])", " ", leaf.tag).strip()
            label = re.sub(r"\s+", " ", label)
            add_detail(details, label, text(leaf))

    return details


def parse_uk(path):
    root = etree.parse(str(path)).getroot()
    snapshot_date = parse_date(root.findtext("DateGenerated"))
    records = []
    for designation in root.findall("Designation"):
        record_id = clean(designation.findtext("UniqueID"))
        details = parse_uk_details(designation)
        add_detail(details, "Date Designated", parse_date(designation.findtext("DateDesignated")))
        add_detail(details, "Last Updated", parse_date(designation.findtext("LastUpdated")))
        record = make_record(
            f"UK-{record_id}",
            parse_primary_name(designation.findall("Names/Name")),
            UK_SOURCE,
            UK_SOURCE_URL,
            parse_date(designation.findtext("DateDesignated")) or snapshot_date,
            details,
        )
        if record:
            records.append(record)
    return records, snapshot_date


def add_named_child_details(details, node, field_map):
    for tag, label in field_map.items():
        add_detail(details, label, node.findtext(tag))


def parse_un_entity(node):
    details = []
    name_parts = [node.findtext(tag) for tag in ["FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME"]]
    name = clean(" ".join(part for part in name_parts if clean(part)))
    add_detail(details, "Registration Number", node.findtext("REGISTRATION_NUMBER"))
    add_detail(details, "UN Reference Number", node.findtext("REFERENCE_NUMBER"))
    add_detail(details, "UN List Type", node.findtext("UN_LIST_TYPE"))
    add_detail(details, "Remark", node.findtext("COMMENTS1"))
    add_detail(details, "Website", node.findtext("WEBSITE"))
    add_detail(details, "INTERPOL Link", node.findtext("INTERPOL_LINK"))

    for alias in node.findall("ENTITY_ALIAS"):
        alias_name = clean(alias.findtext("ALIAS_NAME"))
        quality = clean(alias.findtext("QUALITY")).lower()
        if alias_name and alias_name != name:
            add_detail(details, "a.k.a." if quality in {"", "a.k.a.", "aka"} else quality, alias_name)

    for address in node.findall("ENTITY_ADDRESS"):
        add_detail(details, "address", address.findtext("STREET"))
        add_detail(details, "address", address.findtext("HOUSE"))
        add_detail(details, "address", address.findtext("PO_BOX"))
        add_detail(details, "city", address.findtext("CITY"))
        add_detail(details, "state/province", address.findtext("STATE_PROVINCE"))
        add_detail(details, "postalCode", address.findtext("ZIP_CODE"))
        add_detail(details, "country", address.findtext("COUNTRY"))
        add_detail(details, "Address Note", address.findtext("NOTE"))

    for business in node.findall("BUSINESS_INFO/BUSINESS"):
        add_detail(details, "Business", text(business))

    for prior_name in node.findall("PRIOR_NAME"):
        add_detail(details, "Prior Name", text(prior_name))

    return name, details


def parse_un_individual(node):
    details = []
    name_parts = [node.findtext(tag) for tag in ["FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME"]]
    name = clean(" ".join(part for part in name_parts if clean(part)))
    add_detail(details, "UN Reference Number", node.findtext("REFERENCE_NUMBER"))
    add_detail(details, "UN List Type", node.findtext("UN_LIST_TYPE"))
    add_detail(details, "Gender", node.findtext("GENDER"))
    add_detail(details, "Remark", node.findtext("COMMENTS1"))
    add_detail(details, "Position", node.findtext("DESIGNATION"))
    add_detail(details, "INTERPOL Link", node.findtext("INTERPOL_LINK"))

    for alias in node.findall("INDIVIDUAL_ALIAS"):
        alias_name = clean(alias.findtext("ALIAS_NAME"))
        quality = clean(alias.findtext("QUALITY")).lower()
        if alias_name and alias_name != name:
            add_detail(details, "a.k.a." if quality in {"", "a.k.a.", "aka"} else quality, alias_name)

    for nationality in node.findall("NATIONALITY/VALUE"):
        add_detail(details, "country", text(nationality))

    for date_of_birth in node.findall("INDIVIDUAL_DATE_OF_BIRTH"):
        date_type = clean(date_of_birth.findtext("TYPE_OF_DATE"))
        year = clean(date_of_birth.findtext("YEAR"))
        from_date = clean(date_of_birth.findtext("FROM_DATE"))
        to_date = clean(date_of_birth.findtext("TO_DATE"))
        if date_type.upper() == "EXACT" and year:
            add_detail(details, "Date of Birth", year)
        elif date_type.upper() == "BETWEEN" and (from_date or to_date):
            add_detail(details, "Date of Birth", " - ".join(part for part in [from_date, to_date] if part))
        elif year:
            add_detail(details, "Date of Birth", year)

    for place in node.findall("INDIVIDUAL_PLACE_OF_BIRTH"):
        add_detail(details, "Birth Place", place.findtext("CITY"))
        add_detail(details, "Birth Place", place.findtext("STATE_PROVINCE"))
        add_detail(details, "country", place.findtext("COUNTRY"))

    for address in node.findall("INDIVIDUAL_ADDRESS"):
        add_detail(details, "address", address.findtext("STREET"))
        add_detail(details, "address", address.findtext("HOUSE"))
        add_detail(details, "address", address.findtext("PO_BOX"))
        add_detail(details, "city", address.findtext("CITY"))
        add_detail(details, "state/province", address.findtext("STATE_PROVINCE"))
        add_detail(details, "postalCode", address.findtext("ZIP_CODE"))
        add_detail(details, "country", address.findtext("COUNTRY"))
        add_detail(details, "Address Note", address.findtext("NOTE"))

    for document in node.findall("INDIVIDUAL_DOCUMENT"):
        document_type = clean(document.findtext("TYPE_OF_DOCUMENT")) or "Document"
        parts = [
            clean(document.findtext("NUMBER")),
            clean(document.findtext("ISSUING_COUNTRY")),
            clean(document.findtext("DATE_OF_ISSUE")),
            clean(document.findtext("EXPIRATION_DATE")),
            clean(document.findtext("NOTE")),
        ]
        add_detail(details, document_type, " - ".join(part for part in parts if part))

    return name, details


def parse_un(path):
    root = etree.parse(str(path)).getroot()
    records = []
    for node in root.findall("INDIVIDUALS/INDIVIDUAL"):
        name, details = parse_un_individual(node)
        record = make_record(
            f"UN-{clean(node.findtext('DATAID'))}",
            name,
            UN_SOURCE,
            UN_SOURCE_URL,
            parse_date(node.findtext("LISTED_ON")),
            details,
        )
        if record:
            records.append(record)
    for node in root.findall("ENTITIES/ENTITY"):
        name, details = parse_un_entity(node)
        record = make_record(
            f"UN-{clean(node.findtext('DATAID'))}",
            name,
            UN_SOURCE,
            UN_SOURCE_URL,
            parse_date(node.findtext("LISTED_ON")),
            details,
        )
        if record:
            records.append(record)
    return records


def source_snapshot_dates(records):
    dates = {}
    for record in records:
        date = record.get("effectiveDate", "")
        if date and record["source"] not in dates:
            dates[record["source"]] = date
    return dates


def write_data(records, snapshot_date):
    counts = Counter(record["source"] for record in records)
    serialized = json.dumps(records, ensure_ascii=False, separators=(",", ":"))
    content = (
        f'window.SDN_SNAPSHOT_DATE = "{snapshot_date}";\n'
        f'window.SANCTIONS_SOURCE_COUNTS = {json.dumps(counts, ensure_ascii=False)};\n'
        f"window.SDN_RECORDS = {serialized};\n"
    )
    CURRENT_DATA.write_text(content, encoding="utf-8")


def main():
    records = load_current_records()
    current_snapshot = load_current_snapshot()
    uk_records, uk_snapshot = parse_uk(UK_XML)
    un_records = parse_un(UN_XML)
    records.extend(uk_records)
    records.extend(un_records)
    all_dates = [date for date in source_snapshot_dates(records).values() if date]
    candidate_dates = [date for date in [current_snapshot, uk_snapshot, *official_source_dates(), *all_dates] if date]
    snapshot_date = max(candidate_dates) if candidate_dates else uk_snapshot
    write_data(records, snapshot_date)
    counts = Counter(record["source"] for record in records)
    print(json.dumps(counts, ensure_ascii=False, indent=2))
    print(f"Total: {len(records)}")


if __name__ == "__main__":
    main()
