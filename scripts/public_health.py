"""Verify the Windows deployment through a public Funnel relay, bypassing MagicDNS."""

from ipaddress import IPv4Address
import json
import re
import subprocess
import sys


RESOLVERS = ("https://dns.alidns.com/resolve", "https://doh.pub/resolve")


def request_json(curl, url, *options):
    result = subprocess.run(
        [curl, "--disable", "--silent", "--show-error", "--noproxy", "*",
         "--connect-timeout", "4", "--max-time", "8", "--max-filesize", "65536",
         "--write-out", r"\n%{http_code}", *options, url],
        capture_output=True, encoding="utf-8", errors="replace", timeout=10,
    )
    if result.returncode:
        raise ValueError(f"curl error {result.returncode}")
    body, _, code = result.stdout.rpartition("\n")
    if code != "200":
        raise ValueError(f"HTTP {code}")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("invalid JSON object")
    return data


def public_addresses(answer, domain):
    if answer.get("Status") != 0 or not isinstance(answer.get("Answer"), list):
        return
    for record in answer["Answer"]:
        if not isinstance(record, dict) or record.get("type") != 1:
            continue
        if str(record.get("name")).rstrip(".").lower() != domain:
            continue
        try:
            ip = IPv4Address(str(record.get("data")))
        except ValueError:
            continue
        if ip.is_global and not ip.is_multicast:
            yield str(ip)


def probe(domain, curl):
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.){2,}ts\.net", domain):
        raise RuntimeError("Invalid Tailscale DNS name")
    attempted = set()
    errors = []
    for resolver in RESOLVERS:
        try:
            answer = request_json(curl, f"{resolver}?name={domain}&type=A")
        except (ValueError, subprocess.TimeoutExpired) as error:
            errors.append(f"{resolver}: {error}")
            continue
        for address in public_addresses(answer, domain):
            if address in attempted or len(attempted) >= 4:
                continue
            attempted.add(address)
            try:
                # Keep the original hostname for SNI and certificate verification.
                health = request_json(curl, f"https://{domain}/healthz",
                                      "--resolve", f"{domain}:443:{address}")
                if health.get("status") == "ok" and health.get("db") == "ok":
                    return address
                errors.append(f"{address}: unhealthy application")
            except (ValueError, subprocess.TimeoutExpired) as error:
                errors.append(f"{address}: {error}")
    reason = "Public HTTPS failed" if attempted else "No public DNS address"
    raise RuntimeError(" / ".join([reason, *errors]))


if __name__ == "__main__":
    try:
        print(probe(*sys.argv[1:]))
    except (RuntimeError, OSError) as exc:
        sys.exit(str(exc))
