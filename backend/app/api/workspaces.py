from contextlib import asynccontextmanager
import asyncio
from enum import Enum
import json
import re
from uuid import UUID, uuid5

import strawberry
from fastapi import Request
from graphql import GraphQLError
from strawberry.extensions import MaskErrors
from sqlalchemy import text
from strawberry.fastapi import BaseContext, GraphQLRouter
from strawberry.scalars import JSON

from app.api.auth import ACCESS_COOKIE
from app.core.security import Forbidden, Role, Unauthenticated, WorkspaceNotFound, active_user, read_token
from app.evidence.jobs import queue_job, queue_public_evidence
from app.evidence.knowledge import advance_evidence
from app.evidence.ssrf_guard import public_url


class WorkspaceContext(BaseContext):
    def __init__(self, request: Request):
        self.http = request
        self.state = request.app.state

    @asynccontextmanager
    async def authorized_db(self, *, write: bool = False):
        token = self.http.cookies.get(ACCESS_COOKIE)
        try:
            claims = read_token(self.state.settings, token, "access")
        except Unauthenticated:
            raise GraphQLError("Authentication required", extensions={"code": "UNAUTHENTICATED"}) from None
        connection = self.state.db.begin() if write else self.state.db.connect()
        async with connection as db:
            try:
                user_id = await active_user(db, claims)
            except Unauthenticated:
                raise GraphQLError("Authentication required", extensions={"code": "UNAUTHENTICATED"}) from None
            yield db, user_id

    async def role(self, db, user_id: UUID, workspace_id: UUID, minimum: Role,
                   *, include_deleting: bool = False) -> Role:
        try:
            return await self.state.policy.require(db, user_id, workspace_id, minimum,
                                                   include_deleting=include_deleting)
        except WorkspaceNotFound:
            raise GraphQLError("Workspace not found", extensions={"code": "NOT_FOUND"}) from None
        except Forbidden:
            raise GraphQLError("Insufficient workspace role", extensions={"code": "FORBIDDEN"}) from None


async def context(request: Request) -> WorkspaceContext:
    return WorkspaceContext(request)


@strawberry.type
class Workspace:
    id: UUID
    name: str
    desired_solution: str
    name_is_auto_generated: bool
    role: str
    latest_version_id: UUID | None
    deletion_pending: bool = False


@strawberry.type
class AssessmentVersion:
    id: UUID
    workspace_id: UUID
    version_label: str
    current_step: int
    dag_state: JSON
    parent_version_id: UUID | None


@strawberry.input
class CreateWorkspaceInput:
    desired_solution: str
    name: str | None = None
    org_name: str | None = None
    website_url: str | None = None
    industry: str | None = None
    sub_industry: str | None = None
    target_region: str | None = None


@strawberry.enum
class MemberRole(str, Enum):
    reader = "reader"
    contributor = "contributor"
    admin = "admin"


def workspace_view(row, role: str, latest_version_id: UUID | None, *, deletion_pending: bool = False) -> Workspace:
    return Workspace(
        id=row.id, name=row.name, desired_solution=row.desired_solution,
        name_is_auto_generated=row.name_is_auto_generated, role=role,
        latest_version_id=latest_version_id, deletion_pending=deletion_pending,
    )


async def editable_version(ctx, db, user_id, workspace_id, version_id):
    await ctx.role(db, user_id, workspace_id, Role.contributor)
    # Serialize version and membership changes in this workspace.
    await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), {"id": workspace_id})
    await ctx.role(db, user_id, workspace_id, Role.contributor)
    result = await db.execute(
        text("""SELECT v.id, v.workspace_id, v.version_label, v.current_step, v.dag_state,
                       v.parent_version_id,
                       EXISTS (SELECT 1 FROM approval_events a WHERE a.version_id = v.id) AS locked
                FROM assessment_versions v WHERE v.id = :id AND v.workspace_id = :wid FOR UPDATE"""),
        {"id": version_id, "wid": workspace_id},
    )
    row = result.one_or_none()
    if row is None:
        raise GraphQLError("Assessment version not found", extensions={"code": "NOT_FOUND"})
    return row


def require_draft(version) -> None:
    if version.locked:
        raise GraphQLError("Fork this approved scenario before editing it", extensions={"code": "CONFLICT"})


def version_view(row) -> AssessmentVersion:
    return AssessmentVersion(
        id=row.id, workspace_id=row.workspace_id, version_label=row.version_label,
        current_step=row.current_step, dag_state=row.dag_state, parent_version_id=row.parent_version_id,
    )


async def save_state(db, row, step: int) -> AssessmentVersion:
    current_step = max(row.current_step, step)
    await db.execute(
        text("""UPDATE assessment_versions SET dag_state = CAST(:state AS jsonb), current_step = :step
                WHERE id = :id"""),
        {"state": json.dumps(row.dag_state), "step": current_step, "id": row.id},
    )
    await db.execute(text("UPDATE workspaces SET updated_at = now() WHERE id = :id"), {"id": row.workspace_id})
    view = version_view(row)
    view.current_step = current_step
    return view


@strawberry.type
class Query:
    @strawberry.field
    async def my_workspaces(self, info: strawberry.Info[WorkspaceContext, None]) -> list[Workspace]:
        ctx = info.context
        async with ctx.authorized_db() as (db, user_id):
            result = await db.execute(
                text("""SELECT w.id, w.name, w.desired_solution, w.name_is_auto_generated, m.role, w.deletion_pending,
                           (SELECT v.id FROM assessment_versions v WHERE v.workspace_id = w.id
                            ORDER BY v.created_at DESC, v.id DESC LIMIT 1) AS latest_version_id
                        FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id
                        WHERE m.user_id = :uid AND (NOT w.deletion_pending OR m.role = 'admin')
                        ORDER BY w.updated_at DESC, w.id"""),
                {"uid": user_id},
            )
            return [workspace_view(row, row.role, row.latest_version_id, deletion_pending=row.deletion_pending)
                    for row in result]

    @strawberry.field
    async def workspace(self, info: strawberry.Info[WorkspaceContext, None], id: UUID) -> Workspace:
        ctx = info.context
        async with ctx.authorized_db() as (db, user_id):
            role = await ctx.role(db, user_id, id, Role.reader)
            result = await db.execute(
                text("""SELECT w.id, w.name, w.desired_solution, w.name_is_auto_generated,
                           (SELECT v.id FROM assessment_versions v WHERE v.workspace_id = w.id
                            ORDER BY v.created_at DESC, v.id DESC LIMIT 1) AS latest_version_id
                        FROM workspaces w WHERE w.id = :id"""),
                {"id": id},
            )
            row = result.one_or_none()
            if row is None:
                raise GraphQLError("Workspace not found", extensions={"code": "NOT_FOUND"})
            return workspace_view(row, role.name, row.latest_version_id)

    @strawberry.field
    async def assessment_version(
        self, info: strawberry.Info[WorkspaceContext, None], id: UUID,
    ) -> AssessmentVersion:
        ctx = info.context
        async with ctx.authorized_db() as (db, user_id):
            result = await db.execute(
                text("""SELECT v.id, v.workspace_id, v.version_label, v.current_step, v.dag_state,
                               v.parent_version_id
                        FROM assessment_versions v
                        JOIN workspace_members m ON m.workspace_id = v.workspace_id
                        JOIN workspaces w ON w.id = v.workspace_id
                        WHERE v.id = :id AND m.user_id = :uid AND NOT w.deletion_pending"""),
                {"id": id, "uid": user_id},
            )
            row = result.one_or_none()
            if row is None:
                raise GraphQLError("Assessment version not found", extensions={"code": "NOT_FOUND"})
            return version_view(row)

    @strawberry.field
    async def assessment_versions(self, info: strawberry.Info[WorkspaceContext, None],
                                  workspace_id: UUID) -> list[AssessmentVersion]:
        ctx = info.context
        async with ctx.authorized_db() as (db, user_id):
            await ctx.role(db, user_id, workspace_id, Role.reader)
            rows = await db.execute(
                text("""SELECT id, workspace_id, version_label, current_step, dag_state, parent_version_id
                        FROM assessment_versions WHERE workspace_id = :id ORDER BY created_at DESC, id DESC"""),
                {"id": workspace_id},
            )
            return [version_view(row) for row in rows]


@strawberry.type
class Mutation:
    @strawberry.mutation
    async def delete_workspace(self, info: strawberry.Info[WorkspaceContext, None], workspace_id: UUID) -> bool:
        ctx = info.context
        params = {"id": workspace_id}
        # Close the workspace to writers before cleanup so a failed purge can
        # be retried without workers recreating artifacts or graph nodes.
        async with ctx.authorized_db(write=True) as (db, user_id):
            await ctx.role(db, user_id, workspace_id, Role.admin, include_deleting=True)
            await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), params)
            await ctx.role(db, user_id, workspace_id, Role.admin, include_deleting=True)
            await db.execute(text("UPDATE workspaces SET deletion_pending = true WHERE id = :id"), params)
        async with ctx.authorized_db(write=True) as (db, user_id):
            await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), params)
            await ctx.role(db, user_id, workspace_id, Role.admin, include_deleting=True)
            await db.execute(text("DELETE FROM workspaces WHERE id = :id"), params)
            try:
                async with asyncio.timeout(45):
                    await ctx.state.graph_store.remove_workspace(workspace_id)
                await ctx.state.storage.remove_workspace(workspace_id)
            except Exception:
                raise GraphQLError("Workspace cleanup could not finish. Retry deletion from Workspaces.",
                                   extensions={"code": "WORKSPACE_CLEANUP_FAILED"}) from None
        return True

    @strawberry.mutation
    async def rename_workspace(self, info: strawberry.Info[WorkspaceContext, None],
                               workspace_id: UUID, name: str) -> str:
        name = name.strip()
        if not 1 <= len(name) <= 150:
            raise GraphQLError("Enter a workspace name of 1–150 characters")
        ctx = info.context
        async with ctx.authorized_db(write=True) as (db, user_id):
            await ctx.role(db, user_id, workspace_id, Role.contributor)
            await db.execute(text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"), {"id": workspace_id})
            await ctx.role(db, user_id, workspace_id, Role.contributor)
            await db.execute(text("""UPDATE workspaces SET name = :name,
                              name_is_auto_generated = false, updated_at = now() WHERE id = :id"""),
                             {"id": workspace_id, "name": name})
        return name

    @strawberry.mutation
    async def fork_assessment_version(self, info: strawberry.Info[WorkspaceContext, None],
                                      workspace_id: UUID, version_id: UUID) -> AssessmentVersion:
        ctx = info.context
        async with ctx.authorized_db(write=True) as (db, user_id):
            source = await editable_version(ctx, db, user_id, workspace_id, version_id)
            labels = await db.scalars(
                text("SELECT version_label FROM assessment_versions WHERE workspace_id = :id"),
                {"id": workspace_id},
            )
            numbers = [int(label[3:]) for label in labels if re.fullmatch(r"v1\.\d+", label)]
            rows = await db.execute(
                text("""INSERT INTO assessment_versions
                            (workspace_id, version_label, parent_version_id, current_step, dag_state, created_by)
                        VALUES (:wid, :label, :parent, :step, CAST(:state AS jsonb), :user_id)
                        RETURNING id, workspace_id, version_label, current_step, dag_state, parent_version_id"""),
                {"wid": workspace_id, "label": f"v1.{max(numbers, default=0) + 1}",
                 "parent": source.id, "step": source.current_step, "state": json.dumps(source.dag_state),
                 "user_id": user_id},
            )
            target = rows.one()
            params = {"wid": workspace_id, "source": source.id, "target": target.id}
            await db.execute(text("""
                INSERT INTO version_evidence (workspace_id, version_id, artifact_id)
                SELECT ve.workspace_id, :target, ve.artifact_id
                FROM version_evidence ve JOIN evidence_artifacts a ON a.id = ve.artifact_id AND a.workspace_id = ve.workspace_id
                WHERE ve.workspace_id = :wid AND ve.version_id = :source AND a.processing_status = 'succeeded'
            """), params)
            snapshot = (await db.execute(text("""
                INSERT INTO okf_snapshots (workspace_id, version_id, revision, storage_id, graph)
                SELECT s.workspace_id, :target, s.revision, s.storage_id, s.graph FROM okf_snapshots s
                JOIN assessment_versions v ON v.id = s.version_id AND v.workspace_id = s.workspace_id
                WHERE s.workspace_id = :wid AND s.version_id = :source AND s.revision = v.evidence_revision
                RETURNING revision, storage_id
            """), params)).one_or_none()
            if snapshot is not None:
                storage_id = uuid5(target.id, str(snapshot.storage_id))
                blob = await ctx.state.storage.read(workspace_id, snapshot.storage_id)
                await ctx.state.storage.put(workspace_id, storage_id, blob)
                await db.execute(text("""
                    UPDATE okf_snapshots SET storage_id = :storage
                    WHERE workspace_id = :wid AND version_id = :target AND revision = :revision
                """), {**params, "revision": snapshot.revision, "storage": storage_id})
                await db.execute(text("""
                    UPDATE assessment_versions SET evidence_revision = :revision, okf_bundle_uri = :uri
                    WHERE workspace_id = :wid AND id = :target
                """), {**params, "revision": snapshot.revision, "uri": f"{workspace_id}/{storage_id}"})
                await queue_job(db, workspace_id, target.id, user_id, "graph_projection", revision=snapshot.revision)
            else:
                target.dag_state.get("step2", {}).pop("knowledge", None)
                target.dag_state.get("step3", {}).pop("graph_recommendation", None)
                target.dag_state["enterprise_profile"] = {}
                await db.execute(text("UPDATE assessment_versions SET dag_state = CAST(:dag AS jsonb) WHERE id = :target"),
                                 {"dag": json.dumps(target.dag_state), "target": target.id})
                has_evidence = await db.scalar(text("""
                    SELECT EXISTS (SELECT 1 FROM version_evidence WHERE workspace_id = :wid AND version_id = :target)
                """), params)
                if has_evidence:
                    await advance_evidence(db, workspace_id, target.id, user_id)
            await db.execute(text("UPDATE workspaces SET updated_at = now() WHERE id = :id"), {"id": workspace_id})
            return version_view(target)

    @strawberry.mutation
    async def save_solution_intake(self, info: strawberry.Info[WorkspaceContext, None],
                                   workspace_id: UUID, version_id: UUID, desired_solution: str,
                                   expected_revision: int) -> AssessmentVersion:
        solution = desired_solution.strip()
        if not 1 <= len(solution) <= 20_000:
            raise GraphQLError("Enter a solution of 1–20,000 characters")
        ctx = info.context
        async with ctx.authorized_db(write=True) as (db, user_id):
            version = await editable_version(ctx, db, user_id, workspace_id, version_id)
            require_draft(version)
            field = version.dag_state.setdefault("step1", {}).get("desired_solution", {})
            if field.get("revision", 0) != expected_revision:
                raise GraphQLError("The solution changed. Reload before saving.", extensions={"code": "CONFLICT"})
            if solution != field.get("value"):
                version.dag_state["step1"]["desired_solution"] = {
                    "value": solution, "units": "text", "status": "user_overridden",
                    "source_ref_ids": [], "revision": expected_revision + 1,
                }
                if plan := version.dag_state.get("plan"):
                    plan["stale"] = True
                await advance_evidence(db, workspace_id, version_id, user_id)
            return await save_state(db, version, 2)

    @strawberry.mutation
    async def confirm_evidence_claim(self, info: strawberry.Info[WorkspaceContext, None],
                                     workspace_id: UUID, version_id: UUID, reference_id: UUID,
                                     expected_revision: int, override_value: str | None = None,
                                     rationale: str | None = None) -> AssessmentVersion:
        if override_value is not None and (
            not 1 <= len(override_value.strip()) <= 12_000 or not 1 <= len((rationale or "").strip()) <= 2_000
        ):
            raise GraphQLError("An override requires a value and a rationale")
        ctx = info.context
        async with ctx.authorized_db(write=True) as (db, user_id):
            version = await editable_version(ctx, db, user_id, workspace_id, version_id)
            require_draft(version)
            claim = await db.scalar(
                text("""SELECT r.extracted_claim FROM evidence_references r JOIN version_evidence ve
                          ON ve.workspace_id = r.workspace_id AND ve.artifact_id = r.artifact_id
                        WHERE r.id = :id AND r.workspace_id = :wid AND ve.version_id = :version"""),
                {"id": reference_id, "wid": workspace_id, "version": version_id},
            )
            if claim is None:
                raise GraphQLError("Evidence reference not found", extensions={"code": "NOT_FOUND"})
            reviews = version.dag_state.setdefault("step2", {}).setdefault("reviews", {})
            key = str(reference_id)
            previous = reviews.get(key, {})
            if previous.get("revision", 0) != expected_revision:
                raise GraphQLError("This review changed. Reload before saving.", extensions={"code": "CONFLICT"})
            if override_value is None and claim.get("value") is None:
                raise GraphQLError("This source has no extracted value. Enter a reviewed value to proceed.")
            value = override_value.strip() if override_value is not None else claim["value"]
            reviews[key] = {
                "value": value, "status": "user_overridden" if override_value is not None else "evidence_backed",
                "source_ref_ids": [key], "units": "text", "revision": expected_revision + 1,
                "reviewed_by": str(user_id), "rationale": (rationale or "").strip() or None,
            }
            if plan := version.dag_state.get("plan"):
                plan["stale"] = True
            if override_value is not None:
                await db.execute(
                    text("""INSERT INTO parameter_overrides
                                (workspace_id, version_id, field_path, previous_value, new_value, units,
                                 rationale, overridden_by)
                            VALUES (:wid, :vid, :field, CAST(:previous AS jsonb), CAST(:current AS jsonb),
                                    'text', :rationale, :uid)"""),
                    {"wid": workspace_id, "vid": version_id, "field": f"step2.reviews.{key}",
                     "previous": json.dumps(previous.get("value", claim.get("value"))),
                     "current": json.dumps(value), "rationale": rationale.strip(), "uid": user_id},
                )
            saved = await save_state(db, version, 2)
            await advance_evidence(db, workspace_id, version_id, user_id)
            return saved

    @strawberry.mutation
    async def create_workspace(
        self, info: strawberry.Info[WorkspaceContext, None], input: CreateWorkspaceInput,
    ) -> Workspace:
        solution = input.desired_solution.strip()
        supplied_name = (input.name or "").strip()
        org_name = (input.org_name or "").strip() or None
        website = (input.website_url or "").strip() or None
        industry = (input.industry or "").strip() or None
        sub_industry = (input.sub_industry or "").strip() or None
        target_region = (input.target_region or "").strip() or None
        if not 1 <= len(solution) <= 20000 or len(supplied_name) > 150 or len(org_name or "") > 150:
            raise GraphQLError("Invalid workspace input", extensions={"code": "BAD_USER_INPUT"})
        if max(len(industry or ""), len(sub_industry or ""), len(target_region or "")) > 100:
            raise GraphQLError("Industry fields exceed 100 characters", extensions={"code": "BAD_USER_INPUT"})
        if len(website or "") > 2048:
            raise GraphQLError("Website URL exceeds 2048 characters", extensions={"code": "BAD_USER_INPUT"})
        if website:
            try:
                website = public_url(website).geturl()
            except ValueError as exc:
                raise GraphQLError("Enter a valid public HTTP or HTTPS website", extensions={"code": "BAD_USER_INPUT"}) from exc
        name = supplied_name or " ".join(solution.split())[:80]
        ctx = info.context
        async with ctx.authorized_db(write=True) as (db, user_id):
            result = await db.execute(
                text("""INSERT INTO workspaces
                    (name, desired_solution, name_is_auto_generated, org_name, website_url, industry, sub_industry, created_by)
                    VALUES (:name, :solution, :generated, :org_name, :website, :industry, :sub_industry, :uid)
                    RETURNING id, name, desired_solution, name_is_auto_generated"""),
                {"name": name, "solution": solution, "generated": not supplied_name,
                 "org_name": org_name, "website": website, "industry": industry, "sub_industry": sub_industry, "uid": user_id},
            )
            row = result.one()
            params = {"wid": row.id, "uid": user_id}
            await db.execute(
                text("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (:wid, :uid, 'admin')"),
                params,
            )
            version_id = await db.scalar(
                text("""INSERT INTO assessment_versions (workspace_id, version_label, dag_state, created_by)
                        VALUES (:wid, 'v1.0', jsonb_build_object('enterprise_profile', '{}'::jsonb,
                            'enterprise_context', CAST(:context AS jsonb), 'step1',
                            jsonb_build_object('desired_solution', jsonb_build_object(
                                'value', CAST(:solution AS text), 'units', 'text',
                                'status', 'user_overridden', 'source_ref_ids', '[]'::jsonb,
                                'revision', 1))), :uid)
                        RETURNING id"""),
                {**params, "solution": solution, "context": json.dumps({
                    key: value for key, value in {"organization_name": org_name, "website_url": website,
                                                   "industry": industry, "sub_industry": sub_industry,
                                                   "target_region": target_region}.items() if value
                })},
            )
            if website:
                await queue_public_evidence(db, row.id, version_id, user_id, website)
            elif org_name or industry or sub_industry or target_region:
                await advance_evidence(db, row.id, version_id, user_id)
        return workspace_view(row, "admin", version_id)

    @strawberry.mutation
    async def manage_workspace_member(
        self, info: strawberry.Info[WorkspaceContext, None], workspace_id: UUID,
        member_id: UUID, role: MemberRole | None = None,
    ) -> bool:
        ctx = info.context
        params = {"wid": workspace_id, "member": member_id}
        async with ctx.authorized_db(write=True) as (db, user_id):
            await ctx.role(db, user_id, workspace_id, Role.admin)
            await db.execute(text("SELECT id FROM workspaces WHERE id = :wid FOR UPDATE"), params)
            await ctx.role(db, user_id, workspace_id, Role.admin)
            current = await db.scalar(
                text("SELECT role FROM workspace_members WHERE workspace_id = :wid AND user_id = :member"),
                params,
            )
            if current == "admin" and role != MemberRole.admin:
                remaining = await db.scalar(
                    text("""SELECT count(*) FROM workspace_members m JOIN users u ON u.id = m.user_id
                            WHERE m.workspace_id = :wid AND m.role = 'admin'
                              AND m.user_id <> :member AND u.is_active"""),
                    params,
                )
                if not remaining:
                    raise GraphQLError("The workspace must retain an active administrator")
            if role is None:
                await db.execute(
                    text("DELETE FROM workspace_members WHERE workspace_id = :wid AND user_id = :member"),
                    params,
                )
            else:
                changed = await db.scalar(
                    text("""INSERT INTO workspace_members (workspace_id, user_id, role, added_by)
                            SELECT :wid, id, CAST(:role AS workspace_role), :actor
                            FROM users WHERE id = :member AND is_active
                            ON CONFLICT (workspace_id, user_id) DO UPDATE SET role = EXCLUDED.role
                            RETURNING user_id"""),
                    {**params, "actor": user_id, "role": role.value},
                )
                if changed is None:
                    raise GraphQLError("Active user not found", extensions={"code": "NOT_FOUND"})
        return True


schema = strawberry.Schema(
    query=Query, mutation=Mutation,
    extensions=[lambda: MaskErrors(should_mask_error=lambda error: (
        error.original_error is not None and not isinstance(error.original_error, GraphQLError)
    ))],
)
router = GraphQLRouter(schema, context_getter=context, graphql_ide=None, allow_queries_via_get=False)
