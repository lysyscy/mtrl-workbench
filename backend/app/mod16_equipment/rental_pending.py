"""租赁行待办队列与跨待办保留的行级状态。"""
import json
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import Any

from .common import encoded
from .models import RentalLine


@dataclass
class PendingAction:
    kind: str
    details: dict[str, Any]


@dataclass
class RentalPendingState:
    actions: list[PendingAction]
    next_project: str | None = None
    next_transfer_id: int | None = None
    stop_next: bool = False
    overrides: list[str] = field(default_factory=list)
    suspended_billing: str | None = None
    _extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, line: RentalLine) -> "RentalPendingState":
        data = json.loads(line.pending_meta_json or "{}")
        queue = data.pop("queue", [])
        state = cls(
            actions=[],
            next_project=data.pop("next_project", None),
            next_transfer_id=data.pop("next_transfer_id", None),
            stop_next=data.pop("stop_next", False),
            overrides=data.pop("overrides", []),
            suspended_billing=data.pop("suspended_billing", None),
        )
        if line.pending_action_type == "none":
            state._extra = data
        else:
            state.actions.append(PendingAction(line.pending_action_type, data))
        state.actions.extend(PendingAction(entry["kind"], dict(entry["details"])) for entry in queue)
        return state

    def save(self, line: RentalLine) -> None:
        data = self._extra.copy()
        if self.next_project is not None:
            data["next_project"] = self.next_project
        if self.next_transfer_id is not None:
            data["next_transfer_id"] = self.next_transfer_id
        if self.stop_next:
            data["stop_next"] = True
        if self.overrides:
            data["overrides"] = self.overrides
        if self.suspended_billing is not None:
            data["suspended_billing"] = self.suspended_billing
        if head := self.current:
            line.pending_action_type = head.kind
            data.update(head.details)
            if len(self.actions) > 1:
                data["queue"] = [{"kind": act.kind, "details": act.details} for act in self.actions[1:]]
        else:
            line.pending_action_type = "none"
        line.pending_meta_json = encoded(data) if data else None

    @property
    def current(self) -> PendingAction | None:
        return self.actions[0] if self.actions else None

    def enqueue(self, kind: str, details: dict[str, Any]) -> None:
        if kind == "new_purchase_start" and any(act.kind == kind for act in self.actions):
            return
        self.actions.append(PendingAction(kind, dict(details)))

    def pop_current(self) -> PendingAction | None:
        return self.actions.pop(0) if self.actions else None

    def remove_transfer(self, transfer_id: int) -> None:
        self.actions = [
            act for act in self.actions
            if not (act.kind == "transfer_attribution" and act.details.get("transfer_id") == transfer_id)
        ]

    def set_next_transfer(self, transfer_id: int, project: str) -> None:
        self.next_transfer_id = transfer_id
        self.next_project = project

    def clear_next_transfer(self) -> None:
        self.next_transfer_id = None
        self.next_project = None

    def mark_stop_next(self) -> None:
        self.stop_next = True
        self.suspended_billing = None

    def clear_revival_flags(self) -> None:
        self.stop_next = False
        self.suspended_billing = None

    def record_overrides(self, fields: Collection[str]) -> None:
        self.overrides = sorted(set(self.overrides).union(fields))

    def can_merge(self) -> bool:
        return not self.actions and not self.stop_next and self.suspended_billing is None and not self._extra

    def rename_location(self, old: str, new: str, can_rename: Callable[[int | None, str], bool]) -> bool:
        changed = False
        if self.next_project == old and can_rename(self.next_transfer_id, "to_project"):
            self.next_project = new
            changed = True
        for act in self.actions:
            for name in ("from_project", "to_project"):
                if act.details.get(name) == old and can_rename(act.details.get("transfer_id"), name):
                    act.details[name] = new
                    changed = True
        return changed
