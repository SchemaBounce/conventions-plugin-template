"""The .conventions.lock file: what sync wrote, as hashes. Hashing lives in consumer_check."""
import json

from .consumer_check import LOCK, check_repo, file_hash, pick, read_lock  # noqa: F401


def dump_lock(source, ref, commit, files):
    """Canonical text: sorted keys, 2-space indent, trailing newline."""
    return json.dumps({"source": source, "ref": ref, "commit": commit, "files": files},
                      indent=2, sort_keys=True, ensure_ascii=False) + "\n"
