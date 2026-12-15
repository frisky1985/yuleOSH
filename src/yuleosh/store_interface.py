"""Abstract base class for yuleOSH persistent stores.

Provides a common interface for both SQLite Store and PostgresStore,
enabling polymorphic usage across the codebase.
"""

from abc import ABC, abstractmethod
from typing import Optional

# Sentinel org_id for the shared / global namespace. Per-org keys are stored
# under their own org_id; resolution falls back to GLOBAL_ORG_ID when an org
# has no own key (multi-tenant inheritance, SEC-PK P2).
GLOBAL_ORG_ID = 0


class AbstractStore(ABC):
    """Abstract interface for persistent storage backends.

    Both yuleosh.store.Store (SQLite) and yuleosh.store_pg.PostgresStore
    implement this interface, allowing the codebase to use a single
    Store() factory that returns either backend transparently.
    """

    @abstractmethod
    def setup(self):
        """Explicit initialization — run migrations, create tables, etc."""
        ...

    @abstractmethod
    def close(self):
        """Close the store and release resources."""
        ...

    # ── Organizations ──────────────────────────────────────────────────

    @abstractmethod
    def create_organization(self, name: str, slug: str) -> dict: ...
    @abstractmethod
    def get_organization(self, slug: str) -> Optional[dict]: ...
    @abstractmethod
    def get_organization_by_id(self, org_id: int) -> Optional[dict]: ...
    @abstractmethod
    def count_org_users(self, org_id: int) -> int: ...
    @abstractmethod
    def list_organizations(self) -> list[dict]: ...

    # ── Users ──────────────────────────────────────────────────────────

    @abstractmethod
    def create_user(self, org_id: int, email: str, role: str = "member",
                    password_hash: str = None) -> dict: ...
    @abstractmethod
    def get_user(self, org_id: int, email: str) -> Optional[dict]: ...
    @abstractmethod
    def get_user_by_id(self, user_id: int) -> Optional[dict]: ...
    @abstractmethod
    def list_users(self, org_id: int) -> list[dict]: ...

    # ── Org-scoped projects ────────────────────────────────────────────

    @abstractmethod
    def create_org_project(self, org_id: int, name: str, slug: str,
                           description: str = "") -> dict: ...
    @abstractmethod
    def get_org_project(self, org_id: int, slug: str) -> Optional[dict]: ...
    @abstractmethod
    def get_org_project_by_id(self, project_id: int) -> Optional[dict]: ...
    @abstractmethod
    def list_org_projects(self, org_id: int) -> list[dict]: ...

    # ── Sessions ───────────────────────────────────────────────────────

    @abstractmethod
    def create_session(self, user_id: int, token: str,
                       ttl_hours: int = 24) -> dict: ...
    @abstractmethod
    def get_session(self, token: str) -> Optional[dict]: ...
    @abstractmethod
    def delete_session(self, token: str): ...
    @abstractmethod
    def cleanup_expired_sessions(self): ...

    # ── Spec cache ─────────────────────────────────────────────────────

    @abstractmethod
    def cache_spec_parse(self, spec_path: str, mtime: float,
                         result: dict): ...
    @abstractmethod
    def get_cached_spec_parse(self, spec_path: str,
                              mtime: float) -> Optional[dict]: ...

    # ── API Keys ───────────────────────────────────────────────────────

    @abstractmethod
    def create_api_key(self, key_hash: str, label: str,
                       prefix: str) -> dict: ...
    @abstractmethod
    def get_api_key_by_hash(self, key_hash: str) -> Optional[dict]: ...
    @abstractmethod
    def list_api_keys(self) -> list[dict]: ...
    @abstractmethod
    def revoke_api_key(self, key_id: int) -> bool: ...
    @abstractmethod
    def update_api_key_last_used(self, key_id: int): ...

    # ── Encrypted provider secrets (SEC-PK) ────────────────────────────

    @abstractmethod
    def set_provider_secret(self, provider: str, key_name: str,
                            ciphertext: str, org_id: int = 0) -> dict: ...
    @abstractmethod
    def get_provider_secret_ciphertext(self, provider: str, key_name: str,
                                        org_id: int = 0,
                                        fallback: bool = True) -> Optional[str]: ...
    @abstractmethod
    def list_provider_secrets(self, org_id: int | None = None) -> list[dict]: ...
    @abstractmethod
    def delete_provider_secret(self, secret_id: int) -> bool: ...
    @abstractmethod
    def touch_provider_secret_used(self, provider: str, key_name: str,
                                   org_id: int = 0): ...
    @abstractmethod
    def add_provider_secret_audit(self, actor: str, org_id: int,
                                  provider: str, key_name: str,
                                  action: str) -> dict: ...
    @abstractmethod
    def list_provider_secret_audit(self,
                                   org_id: int | None = None) -> list[dict]: ...

    # ── Pipelines ──────────────────────────────────────────────────────

    @abstractmethod
    def save_pipeline(self, name: str, data: dict): ...
    @abstractmethod
    def get_pipeline(self, name: str) -> Optional[dict]: ...
    @abstractmethod
    def list_pipelines(self) -> list[dict]: ...

    # ── Workspaces (多智能体协同空间, b1) ───────────────────────────────

    @abstractmethod
    def ensure_workspace_for_project(self, project_id: str | int,
                                     name: str | None = None) -> dict: ...
    @abstractmethod
    def get_workspace(self, workspace_id: int) -> Optional[dict]: ...
    @abstractmethod
    def get_workspace_by_project(self, project_id: str | int) -> Optional[dict]: ...
    @abstractmethod
    def list_workspace_projects(self, workspace_id: int) -> list[dict]: ...
    @abstractmethod
    def add_project_to_workspace(self, workspace_id: int, project_id: str | int,
                                 role: str = "member") -> None: ...
    @abstractmethod
    def remove_project_from_workspace(self, workspace_id: int,
                                      project_id: str | int) -> bool: ...
    @abstractmethod
    def set_active_project(self, workspace_id: int, project_id: str | int) -> None: ...
    @abstractmethod
    def set_workspace_status(self, workspace_id: int, status: str) -> None: ...
    @abstractmethod
    def get_latest_pipeline_run_for_project(self, project_id: str | int) -> Optional[dict]: ...

    # ── collab_messages（ADR-003 P1 协作问答审计）────────────────────

    @abstractmethod
    def add_collab_message(self, workspace_id: int, kind: str, text: str,
                           actor: str, role: str | None = None,
                           run_id: str | None = None, project_id: str | None = None,
                           status: str | None = None, artifact_ref: str | None = None,
                           evidence_id: str | None = None,
                           payload: str | None = None) -> dict: ...
    @abstractmethod
    def update_collab_message(self, message_id: int, status: str | None = None,
                              payload: str | None = None) -> Optional[dict]: ...
    @abstractmethod
    def get_collab_message(self, message_id: int) -> Optional[dict]: ...
    @abstractmethod
    def list_collab_messages(self, workspace_id: int, run_id: str | None = None,
                             project_id: str | None = None, kind: str | None = None,
                             limit: int = 200) -> list[dict]: ...

    # ── CI runs ────────────────────────────────────────────────────────

    @abstractmethod
    def save_ci(self, data: dict): ...
    @abstractmethod
    def list_ci(self, limit: int = 10) -> list[dict]: ...

    # ── Reviews ────────────────────────────────────────────────────────

    @abstractmethod
    def save_review(self, task_name: str, data: dict): ...
    @abstractmethod
    def list_reviews(self, limit: int = 10) -> list[dict]: ...

    # ── Evidence ───────────────────────────────────────────────────────

    @abstractmethod
    def log_evidence(self, name: str, type_: str, path: str,
                     size: int = 0, org_id: int | None = None): ...
    @abstractmethod
    def list_evidence(self) -> list[dict]: ...

    # ── Projects ───────────────────────────────────────────────────────

    @abstractmethod
    def init_project(self, name: str, description: str = "", org_id: int | None = None): ...
    @abstractmethod
    def get_project(self, name: str) -> Optional[dict]: ...

    # ── Usage & Subscription ───────────────────────────────────────────

    @abstractmethod
    def record_usage(self, org_id: int, project_id: int,
                     resource: str, amount: int,
                     user_id: int | None = None, run_id: str | None = None,
                     user_email: str | None = None): ...
    @abstractmethod
    def get_monthly_usage(self, org_id: int) -> dict: ...
    @abstractmethod
    def get_monthly_usage_by_user(self, org_id: int) -> list[dict]: ...
    @abstractmethod
    def get_subscription(self, org_id: int) -> Optional[dict]: ...
    @abstractmethod
    def upsert_subscription(self, org_id: int, data: dict): ...
    @abstractmethod
    def update_org_tier(self, org_id: int, tier: str): ...
    @abstractmethod
    def get_org_by_stripe_subscription(self, sub_id: str) -> Optional[dict]: ...

    # ── Stats ──────────────────────────────────────────────────────────

    @abstractmethod
    def record_activity(self, project_name: str): ...
    @abstractmethod
    def get_total_users(self) -> int: ...
    @abstractmethod
    def get_total_projects(self) -> int: ...
    @abstractmethod
    def get_usage_stats(self) -> dict: ...
    @abstractmethod
    def list_projects(self) -> list: ...
    @abstractmethod
    def update_project_spec_path(self, name: str, spec_path: str): ...
    @abstractmethod
    def get_project_stats(self) -> dict: ...
    @abstractmethod
    def count_ci_passed(self) -> int: ...
    @abstractmethod
    def get_pipeline_trend_rows(self, start_iso: str) -> list: ...
    @abstractmethod
    def get_ci_trend_rows(self, start_iso: str) -> list: ...
    @abstractmethod
    def get_review_trend_rows(self, start_iso: str) -> list: ...
    @abstractmethod
    def get_migration_version(self) -> int: ...
    @abstractmethod
    def is_wizard_completed(self) -> bool: ...
    @abstractmethod
    def complete_wizard(self, org_id: int = 0): ...
