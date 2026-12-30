"""The picture reader's container: capped, shut in, and reachable only by those who ask it."""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

COMPOSE = (Path(__file__).parents[2] / "docker" / "docker-compose.yml").read_text()


def _service(name):
    return re.search(rf"\n  {name}:\n(.*?)\n(?=  [\w-]+:\n|\S)", COMPOSE, re.S).group(1)


@pytest.mark.parametrize("line", [
    "mem_limit: 1536m", "memswap_limit: 1536m", "cpus: 2", "read_only: true",
    "- ALL", "- no-new-privileges:true",
])
def test_the_reader_is_capped_and_locked_down(line):
    assert line in _service("picture-reader")


def test_the_reader_gets_no_port_no_secrets_and_no_storage():
    reader = _service("picture-reader")
    for key in ("ports:", "env_file:", "environment:", "volumes:", "- backend"):
        assert key not in reader


def test_only_the_askers_share_its_network():
    on_it = [n for n in re.findall(r"\n  ([\w-]+):\n", COMPOSE) if n != "pictures" and "      - pictures\n" in _service(n) + "\n"]
    assert on_it == ["api", "arq-worker", "picture-reader"]
    network = COMPOSE.split("\n  pictures:\n")[1]
    assert "internal: true" in network and 'inhibit_ipv4: "true"' in network
