"""RFC 1035 DNS wire-format parser & response builder with compression-loop guards."""
from __future__ import annotations

import ipaddress
import secrets
import struct

_MAX_DNS_PACKET_BYTES = 4096
_MAX_POINTER_JUMPS = 16
_MAX_DOMAIN_LEN = 253

QTYPE_NAMES: dict[int, str] = {
    1: "A",
    2: "NS",
    5: "CNAME",
    12: "PTR",
    15: "MX",
    16: "TXT",
    28: "AAAA",
    33: "SRV",
    65: "HTTPS",
    255: "ANY",
}

QTYPE_BY_NAME: dict[str, int] = {v: k for k, v in QTYPE_NAMES.items()}


def parse_dns_question(packet: bytes) -> tuple[int, str, int, int, bytes]:
    """
    Parse the first question from a binary RFC 1035 DNS query packet.
    Returns (tx_id, normalized_domain, qtype, qclass, raw_question_bytes).
    Raises ValueError on malformed, oversized, response, or cyclic-pointer packets.
    """
    if len(packet) < 12 or len(packet) > _MAX_DNS_PACKET_BYTES:
        raise ValueError("DNS packet length out of bounds.")

    tx_id, flags, qdcount, _ancount, _nscount, _arcount = struct.unpack("!HHHHHH", packet[:12])
    if (flags & 0x8000) != 0:
        raise ValueError("Packet is a DNS response, not a query.")
    if qdcount < 1:
        raise ValueError("DNS query has zero questions.")

    labels: list[str] = []
    offset = 12
    end_of_qname: int | None = None
    jumps = 0
    seen_offsets: set[int] = set()
    total_len = 0

    while True:
        if offset >= len(packet):
            raise ValueError("Truncated DNS QNAME.")
        if offset in seen_offsets:
            raise ValueError("Cyclic DNS name compression pointer detected.")
        seen_offsets.add(offset)

        length = packet[offset]
        if length == 0:
            if end_of_qname is None:
                end_of_qname = offset + 1
            break

        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(packet):
                raise ValueError("Truncated DNS compression pointer.")
            ptr = ((length & 0x3F) << 8) | packet[offset + 1]
            if ptr >= offset or ptr >= len(packet):
                raise ValueError("Invalid forward or out-of-bounds DNS compression pointer.")
            jumps += 1
            if jumps > _MAX_POINTER_JUMPS:
                raise ValueError("Exceeded maximum DNS compression pointer hops.")
            if end_of_qname is None:
                end_of_qname = offset + 2
            offset = ptr
            continue

        if (length & 0xC0) != 0:
            raise ValueError("Unsupported DNS label type.")

        offset += 1
        if offset + length > len(packet):
            raise ValueError("Truncated DNS label.")
        label_bytes = packet[offset : offset + length]
        try:
            label = label_bytes.decode("ascii").lower()
        except UnicodeDecodeError as exc:
            raise ValueError("Non-ASCII DNS label.") from exc

        total_len += len(label) + (1 if labels else 0)
        if total_len > _MAX_DOMAIN_LEN:
            raise ValueError("DNS domain exceeds 253 characters.")
        labels.append(label)
        offset += length

    assert end_of_qname is not None
    if end_of_qname + 4 > len(packet):
        raise ValueError("Truncated DNS QTYPE/QCLASS.")

    qtype, qclass = struct.unpack("!HH", packet[end_of_qname : end_of_qname + 4])
    question_slice = packet[12 : end_of_qname + 4]
    domain = ".".join(labels).strip(".")
    if not domain:
        raise ValueError("Empty DNS QNAME.")

    return tx_id, domain, qtype, qclass, question_slice


def build_dns_query(domain: str, qtype: int = 1, tx_id: int | None = None) -> tuple[int, bytes]:
    """Construct a minimal RFC 1035 DNS query packet."""
    clean = domain.strip().strip(".").lower()
    if not clean or len(clean) > _MAX_DOMAIN_LEN:
        raise ValueError("Invalid domain for DNS query.")

    tid = tx_id if tx_id is not None else secrets.randbits(16)
    header = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0)
    qname = bytearray()
    for part in clean.split("."):
        encoded = part.encode("ascii")
        if not encoded or len(encoded) > 63:
            raise ValueError(f"Invalid DNS label: {part}")
        qname.append(len(encoded))
        qname.extend(encoded)
    qname.append(0)
    question = bytes(qname) + struct.pack("!HH", qtype, 1)
    return tid, header + question


def build_dns_response(
    tx_id: int,
    question_slice: bytes,
    qtype: int,
    action: str,
    ip_str: str | None = None,
    ttl: int = 60,
) -> bytes:
    """Build a valid RFC 1035 binary response for sinkholed or locally rewritten queries."""
    is_blocked = action in {"BLOCKED_LIST", "BLOCKED_FOCUS"}

    if qtype == 1 and ip_str:
        rdata = ipaddress.IPv4Address(ip_str).packed
        header = struct.pack("!HHHHHH", tx_id, 0x8180, 1, 1, 0, 0)
        answer = struct.pack("!HHHLH", 0xC00C, 1, 1, ttl, len(rdata)) + rdata
        return header + question_slice + answer

    if qtype == 28 and is_blocked:
        rdata = ipaddress.IPv6Address("::").packed
        header = struct.pack("!HHHHHH", tx_id, 0x8180, 1, 1, 0, 0)
        answer = struct.pack("!HHHLH", 0xC00C, 28, 1, ttl, len(rdata)) + rdata
        return header + question_slice + answer

    if is_blocked:
        # Return NXDOMAIN (RCODE=3) for non-A/AAAA blocked queries
        header = struct.pack("!HHHHHH", tx_id, 0x8183, 1, 0, 0, 0)
        return header + question_slice

    # Empty NOERROR response (e.g. AAAA query against IPv4-only local rewrite)
    header = struct.pack("!HHHHHH", tx_id, 0x8180, 1, 0, 0, 0)
    return header + question_slice


def build_dns_error_response(tx_id: int, question_slice: bytes, rcode: int) -> bytes:
    """Build an explicit RFC 1035 error response (e.g. 1=FORMERR, 2=SERVFAIL, 3=NXDOMAIN, 5=REFUSED)."""
    flags = 0x8180 | (rcode & 0x0F)
    qdcount = 1 if question_slice else 0
    header = struct.pack("!HHHHHH", tx_id & 0xFFFF, flags, qdcount, 0, 0, 0)
    return header + question_slice


def _skip_dns_name(packet: bytes, offset: int) -> int:
    """Advance past a wire-format DNS name (stopping after a compression pointer or null root label)."""
    hops = 0
    while True:
        if offset >= len(packet):
            raise ValueError("Truncated DNS name.")
        length = packet[offset]
        if length == 0:
            return offset + 1
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(packet):
                raise ValueError("Truncated DNS pointer.")
            return offset + 2
        if (length & 0xC0) != 0:
            raise ValueError("Unsupported DNS label type.")
        offset += 1 + length
        hops += 1
        if offset > len(packet) or hops > 128:
            raise ValueError("Invalid DNS name length.")


def extract_first_dns_ip(packet: bytes, expected_qtype: int | None = None) -> str | None:
    """Extract the first matching IPv4 (A) or IPv6 (AAAA) answer address from an RFC 1035 DNS response."""
    if len(packet) < 12 or len(packet) > _MAX_DNS_PACKET_BYTES:
        return None
    try:
        _tx_id, flags, qdcount, ancount, _nscount, _arcount = struct.unpack("!HHHHHH", packet[:12])
        if (flags & 0x000F) != 0 or ancount < 1:
            return None
        offset = 12
        for _ in range(qdcount):
            offset = _skip_dns_name(packet, offset)
            offset += 4
            if offset > len(packet):
                return None
        for _ in range(ancount):
            offset = _skip_dns_name(packet, offset)
            if offset + 10 > len(packet):
                return None
            rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", packet[offset : offset + 10])
            offset += 10
            if offset + rdlen > len(packet):
                return None
            rdata = packet[offset : offset + rdlen]
            offset += rdlen
            if rclass == 1:
                if rtype == 1 and rdlen == 4 and expected_qtype in {None, 1}:
                    return str(ipaddress.IPv4Address(rdata))
                if rtype == 28 and rdlen == 16 and expected_qtype in {None, 28}:
                    return str(ipaddress.IPv6Address(rdata))
    except (ValueError, struct.error):
        return None
    return None
