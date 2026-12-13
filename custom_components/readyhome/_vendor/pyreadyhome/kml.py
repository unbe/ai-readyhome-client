"""KML exporter for WWZ readyhome+ charging points (compatible with Google My Maps)."""

from __future__ import annotations

from collections.abc import Iterable
import xml.etree.ElementTree as ET

from .models import ChargingPoint, Connector

KML_NS = "http://www.opengis.net/kml/2.2"

_STATUS_STYLES: dict[str, tuple[str, str]] = {
    "status-available": (
        "Available",
        "https://maps.google.com/mapfiles/kml/paddle/grn-circle.png",
    ),
    "status-occupied": (
        "Occupied",
        "https://maps.google.com/mapfiles/kml/paddle/ylw-circle.png",
    ),
    "status-unavailable": (
        "Unavailable / Faulted",
        "https://maps.google.com/mapfiles/kml/paddle/red-circle.png",
    ),
    "status-unknown": (
        "Unknown",
        "https://maps.google.com/mapfiles/kml/paddle/wht-circle.png",
    ),
}


def _style_id_for_cp(cp: ChargingPoint) -> str:
    status = (cp.status or "").lower()
    if status == "available":
        return "status-available"
    if status == "occupied":
        return "status-occupied"
    if status in ("unavailable", "faulted"):
        return "status-unavailable"
    return "status-unknown"


def _format_connector_line(conn: Connector) -> str:
    parts = [f"Connector {conn.label or conn.id}"]
    if conn.status:
        parts.append(conn.status)
    if conn.connector_type:
        ct = conn.connector_type
        spec = " / ".join(
            bit
            for bit in (
                ct.plug_type,
                f"{ct.max_power_rating:g} kW" if ct.max_power_rating is not None else None,
            )
            if bit
        )
        if spec:
            parts.append(spec)
    if conn.evse_id:
        parts.append(f"EVSE: {conn.evse_id}")
    parts.append(f"ID: {conn.id}")
    return " | ".join(parts)


def _format_description(cp: ChargingPoint) -> str:
    lines: list[str] = []
    addr_parts = [
        p
        for p in (
            cp.address,
            " ".join(x for x in (cp.zip_code, cp.city) if x).strip() or None,
            cp.country,
        )
        if p
    ]
    if addr_parts:
        lines.append(f"Address: {', '.join(addr_parts)}")
    if cp.status:
        lines.append(f"Status: {cp.status}")
    if cp.access_type:
        lines.append(f"Access: {cp.access_type}")
    lines.append(f"CP ID: {cp.id}")
    if cp.connectors:
        lines.append("Connectors:")
        for conn in cp.connectors:
            lines.append(f"- {_format_connector_line(conn)}")
    return "\n".join(lines)


def charging_points_to_kml(
    charging_points: Iterable[ChargingPoint],
    *,
    name: str = "WWZ readyhome+ Charging Points",
) -> str:
    """Serialize `ChargingPoint` objects with coordinates into a KML 2.2 document."""
    kml = ET.Element("kml", {"xmlns": KML_NS})
    doc = ET.SubElement(kml, "Document")
    ET.SubElement(doc, "name").text = name

    for style_id, (_, icon_href) in _STATUS_STYLES.items():
        style = ET.SubElement(doc, "Style", {"id": style_id})
        icon_style = ET.SubElement(style, "IconStyle")
        icon = ET.SubElement(icon_style, "Icon")
        ET.SubElement(icon, "href").text = icon_href

    for cp in charging_points:
        if cp.latitude is None or cp.longitude is None:
            continue
        placemark = ET.SubElement(doc, "Placemark")
        ET.SubElement(placemark, "name").text = cp.public_name or cp.label or cp.id
        ET.SubElement(placemark, "styleUrl").text = f"#{_style_id_for_cp(cp)}"
        ET.SubElement(placemark, "description").text = _format_description(cp)
        point = ET.SubElement(placemark, "Point")
        ET.SubElement(point, "coordinates").text = f"{cp.longitude},{cp.latitude},0"

    ET.indent(kml, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(kml, encoding="unicode") + "\n"
