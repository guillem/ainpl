"""Compact AINPL file arm for the cross-module discovery comparison."""

import re

from discovery import changed_cap
from discovery_project import Project


class CompactProject(Project):
    def __init__(self, root, binary, fixture):
        fixture.paths = {key: path[:-5] + ".ain" for key, path in fixture.paths.items()}
        super().__init__("ainpl-semantic", root, binary, fixture)
        self.text = True
        rendered = self.native.batch([{"op": "project", "id": key} for key in self.baseline])
        self.original_text = {}
        for key, source in zip(self.baseline, rendered):
            path = self.fixture.paths[key]
            destination = self.files / path
            destination.parent.mkdir(exist_ok=True)
            destination.write_text(source, encoding="utf-8")
            self.original_text[path] = source

    def candidate(self):
        for path, original in self.original_text.items():
            source = self.source(path)
            if source != original:
                self.native.call("replace_projection", tx=self.tx, id=self.by_path[path], text=source)
        self.native.call("commit_transaction", tx=self.tx)
        return self.native.call("export_program")["functions"]


def reference(channel):
    hits = (yield {"op": "search", "query": "quote"})["result"]
    (entry,) = sorted({h["file"] for h in hits if h["file"].startswith(channel + "/")})
    source = (yield {"op": "read", "file": entry})["result"]
    key = re.search(r"^  = @(\w+)\(", source, re.MULTILINE).group(1)
    hits = (yield {"op": "search", "query": f"@{key}("})["result"]
    (policy,) = sorted({h["file"] for h in hits if "::" in h["text"]})
    callers = sorted({h["file"] for h in hits if h["text"].startswith("= ")})
    source = (yield {"op": "read", "file": policy})["result"]
    body = re.search(r"^  = (.+)$", source, re.MULTILINE).group(1)
    yield {"op": "edit", "file": policy, "old": body, "new": changed_cap(body)}
    yield {"op": "finish", "affected": callers}
