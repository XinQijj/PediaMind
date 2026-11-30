"""Plugin manifest and registry.

Design borrowed from intent-bound permission governance (e.g. qybaihe/SkillTrust) and from
booking skills that only prepare an official order link (qybaihe/qg-skill):
  * least privilege: a provider lists the data categories and network hosts it needs
  * write operations are two-phase: preview first, then an explicit user confirmation
  * every sensitive action is written to the audit table
"""
from dataclasses import asdict, dataclass, field


@dataclass
class Manifest:
    kind: str                                   # hospitals | registration | ocr | email | calendar | llm
    provider: str                               # mock | amap | deeplink | vlm | smtp | outbox | ...
    title: str
    is_mock: bool
    data_categories: list = field(default_factory=list)   # e.g. 位置, 病历图片, 孩子姓名/年龄
    network_hosts: list = field(default_factory=list)
    requires_user_confirmation: bool = False
    tested_on_this_machine: bool = True
    setup: list = field(default_factory=list)  # env vars or files needed for the real provider
    notes: str = ""

    def to_dict(self):
        return asdict(self)


class Plugin:
    manifest: Manifest

    def capabilities(self) -> dict:
        return self.manifest.to_dict()


_REGISTRY = {}


def register(kind: str, plugin: Plugin) -> None:
    _REGISTRY[kind] = plugin


def get(kind: str) -> Plugin:
    if not _REGISTRY:
        from . import loader                     # noqa: F401  (populates the registry)
        loader.load_all()
    return _REGISTRY[kind]


def all_manifests() -> list:
    if not _REGISTRY:
        from . import loader
        loader.load_all()
    return [p.capabilities() for p in _REGISTRY.values()]
