#!/usr/bin/env python3
"""Add or remove a review app's custom domain on Heroku and Cloudflare"""

# Standard Library
import os
import sys

# Third Party
import requests

HEROKU_APP_NAME = os.environ["HEROKU_APP_NAME"]
REVIEW_APP_BASE_DOMAIN = os.environ.get("REVIEW_APP_BASE_DOMAIN", "herokuapp.com")
HOSTNAME = f"{HEROKU_APP_NAME}.{REVIEW_APP_BASE_DOMAIN}"
SERVICE_USER_AGENT = os.environ.get("SERVICE_USER_AGENT", "muckrock requests")
USER_AGENT = f"{requests.utils.default_user_agent()} {SERVICE_USER_AGENT} review-app"

HEROKU_API_URL = "https://api.heroku.com"
CLOUDFLARE_API_URL = "https://api.cloudflare.com/client/v4"

# The Cloudflare token only accepts requests from Fixie's static IPs
os.environ["https_proxy"] = os.environ["FIXIE_URL"]

def heroku_headers():
    """Headers for the Heroku Platform API"""
    return {
        "Accept": "application/vnd.heroku+json; version=3",
        "Authorization": f"Bearer {os.environ['HEROKU_API_KEY']}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }


def cloudflare_headers():
    """Headers for the Cloudflare API"""
    return {
        "Authorization": f"Bearer {os.environ['CLOUDFLARE_API_TOKEN']}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }


def cloudflare_records_url():
    """DNS records endpoint for the zone"""
    return f"{CLOUDFLARE_API_URL}/zones/{os.environ['CLOUDFLARE_ZONE_ID']}/dns_records"


def add_heroku_domain():
    """Attach the hostname to the review app and return its DNS target"""
    domain_url = f"{HEROKU_API_URL}/apps/{HEROKU_APP_NAME}/domains"
    resp = requests.get(
        f"{domain_url}/{HOSTNAME}", headers=heroku_headers(), timeout=30
    )
    if resp.status_code == 404:
        resp = requests.post(
            domain_url,
            json={"hostname": HOSTNAME, "sni_endpoint": None},
            headers=heroku_headers(),
            timeout=30,
        )
    resp.raise_for_status()
    dns_target = resp.json()["cname"]
    print(f"Heroku domain {HOSTNAME} has DNS target {dns_target}")
    return dns_target


def find_cloudflare_records():
    """Return the CNAME records for the hostname"""
    resp = requests.get(
        cloudflare_records_url(),
        params={"type": "CNAME", "name": HOSTNAME},
        headers=cloudflare_headers(),
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["result"]


def add_cloudflare_record(dns_target):
    """Create or update a DNS-only CNAME pointing the hostname at Heroku"""
    record = {
        "type": "CNAME",
        "name": HOSTNAME,
        "content": dns_target,
        "proxied": False,
        "ttl": 1,
        "comment": f"Heroku review app {HEROKU_APP_NAME}",
    }
    existing = find_cloudflare_records()
    if existing:
        resp = requests.patch(
            f"{cloudflare_records_url()}/{existing[0]['id']}",
            json=record,
            headers=cloudflare_headers(),
            timeout=30,
        )
    else:
        resp = requests.post(
            cloudflare_records_url(),
            json=record,
            headers=cloudflare_headers(),
            timeout=30,
        )
    resp.raise_for_status()
    print(f"Cloudflare CNAME {HOSTNAME} -> {dns_target}")


def remove_cloudflare_records():
    """Delete the hostname's CNAME records"""
    for record in find_cloudflare_records():
        resp = requests.delete(
            f"{cloudflare_records_url()}/{record['id']}",
            headers=cloudflare_headers(),
            timeout=30,
        )
        resp.raise_for_status()
        print(f"Deleted Cloudflare record {record['name']}")


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("add", "remove"):
        print("Usage: ./review_app_domain.py <add|remove>")
        sys.exit(1)

    if REVIEW_APP_BASE_DOMAIN == "herokuapp.com":
        print("No custom review app domain configured, skipping")
        sys.exit(0)

    action = sys.argv[1]
    if action == "add":
        dns_target = add_heroku_domain()
        add_cloudflare_record(dns_target)
    elif action == "remove":
        remove_cloudflare_records()
