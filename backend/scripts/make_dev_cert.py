"""Make a self-signed TLS certificate for running CineLog over HTTPS on a laptop (NFR-06).

    python -m scripts.make_dev_cert            # writes certs/dev-cert.pem and certs/dev-key.pem (valid 1 year)

Then start the site with start_https.bat (or the uvicorn line it contains). The browser warns once because the
certificate is self-signed; that is expected for a laptop demo. For a real server use a certificate from Let's Encrypt
(the Caddy setup in deploy/ does that automatically). The key file stays on your machine: certs/ is git-ignored.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import os

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def main(out: str = "certs") -> None:
    os.makedirs(out, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "CineLog dev")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                        x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    with open(os.path.join(out, "dev-key.pem"), "wb") as fh:
        fh.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    with open(os.path.join(out, "dev-cert.pem"), "wb") as fh:
        fh.write(cert.public_bytes(serialization.Encoding.PEM))
    print(f"wrote {out}/dev-cert.pem and {out}/dev-key.pem (localhost, 127.0.0.1; valid 365 days)")


if __name__ == "__main__":
    main()
