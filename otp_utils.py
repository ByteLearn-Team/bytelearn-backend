"""Compatibility adapter. Never print or log codes on SMTP failure."""

import hashlib, secrets, asyncio


def generate_otp(length=6):
    return "".join(secrets.choice("0123456789") for _ in range(length))


def hash_otp(otp):
    return hashlib.sha256(otp.encode()).hexdigest()


async def send_otp_email(to_email, otp, db=None, name=None):
    from accounts import deliver

    await asyncio.to_thread(deliver, to_email, otp, "verification")
    return True
