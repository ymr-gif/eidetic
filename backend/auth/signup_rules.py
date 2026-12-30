"""Name and password rules for new accounts, applied at sign-up only."""
import unicodedata

from fastapi import HTTPException

import config
from services.demo import DEMO_USERNAME_PREFIX

USERNAME_MIN, USERNAME_MAX = 3, 64
PASSWORD_MIN = 8
PASSWORD_MAX_BYTES = 72  # bcrypt ignores or refuses anything past this

_COMMON_PASSWORDS = frozenset("""
12345678 123456789 1234567890 12345678910 87654321 11111111 00000000 88888888
password password1 password12 password123 passw0rd p@ssw0rd p@ssword
qwertyui qwertyuiop qwerty12 qwerty123 1q2w3e4r 1qaz2wsx asdfghjkl zxcvbnm1
iloveyou sunshine princess football baseball superman trustno1 letmein1
welcome1 welcome123 admin123 administrator changeme changeme123 abcd1234
abc12345 a1b2c3d4 starwars whatever computer internet michelle jennifer
""".split())


def _refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


def clean_username(raw: str) -> str:
    """The name as it will be stored, or a 422 saying what is wrong with it."""
    username = raw.strip()
    if len(username) < USERNAME_MIN:
        raise _refuse("username too short")
    if len(username) > USERNAME_MAX:
        raise _refuse(f"username too long ({USERNAME_MAX} characters at most)")
    # Unicode "C*" (control, invisible, private-use) lets two names look alike.
    if any(unicodedata.category(ch).startswith("C") for ch in username):
        raise _refuse("username has hidden characters")
    # NFKC folds look-alike forms such as full-width letters.
    folded = unicodedata.normalize("NFKC", username).casefold()
    if folded != username.casefold():
        raise _refuse("username has unusual characters")
    # The demo clean-up deletes every account whose name starts this way.
    if folded.startswith(DEMO_USERNAME_PREFIX) or folded == config.DEMO_SEED_USERNAME.casefold():
        raise _refuse("username is reserved")
    return username


def check_new_password(password: str, username: str) -> None:
    if len(password) < PASSWORD_MIN:
        raise _refuse(f"password too short ({PASSWORD_MIN} characters at least)")
    if len(password.encode()) > PASSWORD_MAX_BYTES:
        raise _refuse(f"password too long ({PASSWORD_MAX_BYTES} bytes at most)")
    if "\x00" in password:
        raise _refuse("password has hidden characters")
    if password.lower() in _COMMON_PASSWORDS or password.casefold() == username.casefold():
        raise _refuse("password too easy to guess")
