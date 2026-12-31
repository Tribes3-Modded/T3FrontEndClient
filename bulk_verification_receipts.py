"""Bounded, optional retained hashes for immutable bulk assets only.

Like the original game's existing 24-hour identity cache, these receipts are a
performance hint, not authentication against a privileged metadata-forging user.
Every consumer still compares the digest to its current manifest. Executables,
scripts, manifests, settings and runtime DLLs never qualify for retention.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from verified_file_cache import MAX_MERGED_HOST_FILES

# FIX(bulk-receipt-headroom) T3BackEndServer#1475, T3FrontEndClient#1064: retain the smaller assets too.
# Depends on: the merged inventory limit and format-1 identity checks. Long keys can hit the byte bound first.
MAX_ENTRIES = MAX_MERGED_HOST_FILES
LIMIT = MAX_ENTRIES * 512  # Average allowance per path and record, not a per-path restriction.
MAX_AGE = 86400


class BulkReceipts:
    def __init__(self, package, workspace, *, clock=time.time):
        self.content = Path(package).resolve(strict=True) / 'content'
        self.assets = Path(workspace).resolve(strict=True) / 'asset-cache'
        self.clock = clock
        self.namespace = hashlib.sha256(str(Path(package).resolve(strict=True)).encode()).hexdigest()
        directory = Path(workspace) / 'verification-cache'
        directory.mkdir(exist_ok=True)
        if directory.is_symlink() or directory.is_junction() or not directory.is_dir():
            raise ValueError('Verification-cache directory must be a real directory.')
        self.path = directory / (self.namespace + '.json')
        self.records = {}
        self.writable = True
        self.dirty = False
        self.pending_bytes = 0
        self.last_flush = self.clock()
        try:
            if self.path.is_symlink() or self.path.is_junction():
                raise ValueError('Linked receipt is not owned cache data.')
            with self.path.open('rb') as stream:
                # A request for LIMIT bytes would reserve 128 MiB even for a tiny receipt.
                size = stream.seek(0, os.SEEK_END)
                if size > LIMIT:
                    raise ValueError('Receipt exceeded its bound.')
                stream.seek(0)
                raw = stream.read(size + 1)
                if len(raw) != size:
                    raise ValueError('Receipt size changed during read.')
            data = json.loads(raw)
            if (not isinstance(data, dict) or data.get('format') != 1
                    or data.get('namespace') != self.namespace
                    or not isinstance(data.get('records'), dict) or len(data['records']) > MAX_ENTRIES):
                raise ValueError('Unknown receipt format.')
            self.records = data['records']
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, RecursionError):
            # Retain unfamiliar/corrupt data. A cache miss restores normal hashing.
            self.writable = False

    def eligible(self, path):
        path = Path(path)
        if self.content in path.parents:
            return path.suffix.lower() in ('.uasset', '.umap', '.uexp', '.ubulk')
        return (path.parent.parent == self.assets and re.fullmatch('[0-9a-f]{64}\\.asset', path.name) is not None
                and path.parent.name == path.name[:2])

    def get(self, path, identity, *, max_age=MAX_AGE):
        if not self.eligible(path):
            return None
        record = self.records.get(str(path))
        if not isinstance(record, dict):
            return None
        stamp = record.get('verified_at')
        digest = record.get('sha256')
        now = self.clock()
        if (type(stamp) not in (int, float) or not now - min(max_age, MAX_AGE) < stamp <= now
                or record.get('identity') != list(identity) or not isinstance(digest, str)
                or re.fullmatch('[0-9a-f]{64}', digest) is None):
            return None
        return digest, now - stamp

    def put(self, path, identity, digest):
        if self.eligible(path):
            self.records[str(path)] = dict(identity=list(identity), sha256=digest, verified_at=self.clock())
            self.dirty = True
            self.pending_bytes += identity[2]
            # A checkpoint rewrites the entire table. Keep the original cadence per 10,000
            # rows up to 1 GiB of new hashes, or 15 seconds of active verification.
            batches = min(8, (len(self.records) + 9_999) // 10_000)
            if self.writable and (self.pending_bytes >= batches * 128 * 1024 * 1024
                                  or self.clock() - self.last_flush >= 15):
                try:
                    self.flush()
                except (OSError, ValueError):
                    self.writable = False

    def flush(self):
        if not self.writable or not self.dirty:
            return
        stamp = self.clock()
        records = {key: value for key, value in self.records.items()
                   if isinstance(value, dict) and type(value.get('verified_at')) in (int, float)
                   and stamp - MAX_AGE < value['verified_at'] <= stamp}
        # A full catalog scan can exceed both bounds. Newest-first then
        # evicts previously verified maps for tiny files at the end of a scan.
        # Rank by bytes saved, with stable ties. Hits never renew verified_at.
        def priority(key):
            identity = records[key].get('identity')
            size = identity[2] if isinstance(identity, list) and len(identity) == 5 else None
            return (-size if type(size) is int and size >= 0 else 0, key)

        keys = sorted(records, key=priority)[:MAX_ENTRIES]
        while keys:
            selected = {key: records[key] for key in keys}
            raw = (json.dumps(dict(format=1, namespace=self.namespace, records=selected),
                              separators=(',', ':')) + '\n').encode()
            if len(raw) <= LIMIT:
                break
            # Long or escaped paths may hit the byte cap before the count cap.
            keys = keys[:min(len(keys) - 1, len(keys) * LIMIT // len(raw))]
        else:
            return
        temporary = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
        with temporary.open('xb') as stream:
            stream.write(raw)
        if self.path.is_symlink() or self.path.is_junction():
            raise ValueError('Receipt path became a link; temporary retained.')
        os.replace(temporary, self.path)
        self.dirty = False
        self.pending_bytes = 0
        self.last_flush = self.clock()
