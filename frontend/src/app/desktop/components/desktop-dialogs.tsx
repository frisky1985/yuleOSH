"use client";

import type { Dispatch, SetStateAction } from "react";

import { AccountInfoDialog } from "@/components/account/account-info-dialog";
import { UserSettingsDialog } from "@/components/account/user-settings-dialog";
import { DesktopLLMSettingsDialog } from "@/components/account/desktop-llm-settings-dialog";
import { LogoutConfirmDialog } from "@/components/account/logout-confirm-dialog";
import { EvidenceWorkbenchDialog } from "@/components/desktop/evidence-workbench-dialog";
import { PipelineRunDialog } from "@/components/desktop/pipeline-run-dialog";
import { ProjectWizardDialog } from "@/components/desktop/project-wizard-dialog";
import type { ProjectLite, TemplateApplyResult } from "@/components/desktop/project-wizard-dialog";
import { TraceabilityDialog } from "@/components/desktop/traceability-dialog";
import { BaselineDialog } from "@/components/desktop/baseline-dialog";
import { ChangeRequestDialog } from "@/components/desktop/change-request-dialog";
import { ComplianceDialog } from "@/components/desktop/compliance-dialog";
import { QualityGatesDialog } from "@/components/desktop/quality-gates-dialog";
import { IssueTrackerDialog } from "@/components/desktop/issue-tracker-dialog";
import { QaAuditDialog } from "@/components/desktop/qa-audit-dialog";
import { ProjectMgmtDialog } from "@/components/desktop/project-mgmt-dialog";
import { ReviewCenterDialog } from "@/components/desktop/review-center-dialog";
import { BulkReviewConfirmDialog } from "@/components/desktop/bulk-review-confirm-dialog";
import { CommandPalette } from "@/components/desktop/command-palette";
import type { CommandActionKey } from "@/components/desktop/command-palette";
import type { GovernanceKey } from "@/components/desktop/governance-menu";

import type { ProjectMeta } from "../workspace-state";

export interface DialogSession {
  email: string;
  org_name?: string | null;
  user_id?: number | string;
}

export interface BulkConfirmState {
  scope: "section" | "all";
  section?: string;
  status: "approved" | "rejected" | "needs_revision";
  label: string;
}

export function DesktopDialogs({
  showNewProject,
  setShowNewProject,
  onProjectCreated,
  showEvidenceWorkbench,
  setShowEvidenceWorkbench,
  showTraceability,
  setShowTraceability,
  showBaselines,
  setShowBaselines,
  showChangeRequests,
  setShowChangeRequests,
  showCompliance,
  setShowCompliance,
  showQualityGates,
  setShowQualityGates,
  showIssues,
  setShowIssues,
  showQa,
  setShowQa,
  showPm,
  setShowPm,
  showReviews,
  setShowReviews,
  reviewInitialFilter,
  projectId,
  onOpenArtifact,
  bulkConfirm,
  setBulkConfirm,
  onConfirmBulk,
  session,
  accountOpen,
  setAccountOpen,
  settingsOpen,
  setSettingsOpen,
  onOpenLlm,
  llmSettingsOpen,
  setLlmSettingsOpen,
  logoutOpen,
  setLogoutOpen,
  runDetailJob,
  setRunDetailJob,
  running,
  onRerun,
  onInspectLayer,
  showPalette,
  setShowPalette,
  projects,
  activeId,
  artifactFiles,
  recentFiles,
  selectedFile,
  notificationsOn,
  isDesktop,
  onSelectProject,
  onOpenFile,
  onGovernance,
  onPaletteAction,
}: {
  showNewProject: boolean;
  setShowNewProject: Dispatch<SetStateAction<boolean>>;
  onProjectCreated: (project: ProjectLite, template: TemplateApplyResult | null) => void;
  showEvidenceWorkbench: boolean;
  setShowEvidenceWorkbench: Dispatch<SetStateAction<boolean>>;
  showTraceability: boolean;
  setShowTraceability: Dispatch<SetStateAction<boolean>>;
  showBaselines: boolean;
  setShowBaselines: Dispatch<SetStateAction<boolean>>;
  showChangeRequests: boolean;
  setShowChangeRequests: Dispatch<SetStateAction<boolean>>;
  showCompliance: boolean;
  setShowCompliance: Dispatch<SetStateAction<boolean>>;
  showQualityGates: boolean;
  setShowQualityGates: Dispatch<SetStateAction<boolean>>;
  showIssues: boolean;
  setShowIssues: Dispatch<SetStateAction<boolean>>;
  showQa: boolean;
  setShowQa: Dispatch<SetStateAction<boolean>>;
  showPm: boolean;
  setShowPm: Dispatch<SetStateAction<boolean>>;
  showReviews: boolean;
  setShowReviews: Dispatch<SetStateAction<boolean>>;
  reviewInitialFilter: "all" | "unreviewed" | "approved" | "rejected" | "needs_revision";
  projectId: string | null;
  onOpenArtifact: (path: string) => void;
  bulkConfirm: BulkConfirmState | null;
  setBulkConfirm: Dispatch<SetStateAction<BulkConfirmState | null>>;
  onConfirmBulk: () => void;
  session: DialogSession | null;
  accountOpen: boolean;
  setAccountOpen: Dispatch<SetStateAction<boolean>>;
  settingsOpen: boolean;
  setSettingsOpen: Dispatch<SetStateAction<boolean>>;
  onOpenLlm: () => void;
  llmSettingsOpen: boolean;
  setLlmSettingsOpen: Dispatch<SetStateAction<boolean>>;
  logoutOpen: boolean;
  setLogoutOpen: Dispatch<SetStateAction<boolean>>;
  runDetailJob: string | null;
  setRunDetailJob: Dispatch<SetStateAction<string | null>>;
  running: boolean;
  onRerun: (fromStage?: string) => void;
  onInspectLayer: (layerPath: string) => void;
  showPalette: boolean;
  setShowPalette: Dispatch<SetStateAction<boolean>>;
  projects: ProjectMeta[];
  activeId: string | null;
  artifactFiles: string[];
  recentFiles: string[];
  selectedFile: string | null;
  notificationsOn: boolean;
  isDesktop: boolean;
  onSelectProject: Dispatch<SetStateAction<string | null>>;
  onOpenFile: (path: string) => void;
  onGovernance: (key: GovernanceKey) => void;
  onPaletteAction: (action: CommandActionKey) => void;
}) {
  return (
    <>
      {/* ── New project wizard ─────────────────────────────────────────── */}
      <ProjectWizardDialog
        open={showNewProject}
        onOpenChange={setShowNewProject}
        onCreated={onProjectCreated}
      />

      {/* ── 异常优先的证据治理工作台 ─────────────────────────────────── */}
      <EvidenceWorkbenchDialog
        open={showEvidenceWorkbench}
        onOpenChange={setShowEvidenceWorkbench}
        projectId={projectId}
      />

      {/* ── ASPICE traceability matrix + audit chain ───────────────────── */}
      <TraceabilityDialog
        open={showTraceability}
        onOpenChange={setShowTraceability}
        projectId={projectId}
        onOpenArtifact={onOpenArtifact}
      />

      {/* ── Configuration baselines ────────────────────────────────────── */}
      <BaselineDialog
        open={showBaselines}
        onOpenChange={setShowBaselines}
        projectId={projectId}
      />

      {/* ── Change requests + impact analysis ──────────────────────────── */}
      <ChangeRequestDialog
        open={showChangeRequests}
        onOpenChange={setShowChangeRequests}
        projectId={projectId}
      />

      {/* ── ASPICE compliance dashboard ────────────────────────────────── */}
      <ComplianceDialog
        open={showCompliance}
        onOpenChange={setShowCompliance}
        projectId={projectId}
      />

      {/* ── Quality gate board ─────────────────────────────────────────── */}
      <QualityGatesDialog
        open={showQualityGates}
        onOpenChange={setShowQualityGates}
        projectId={projectId}
      />

      {/* ── Issue tracker (SUP.9) ──────────────────────────────────────── */}
      <IssueTrackerDialog
        open={showIssues}
        onOpenChange={setShowIssues}
        projectId={projectId}
      />

      {/* ── QA audit (SUP.1) ───────────────────────────────────────────── */}
      <QaAuditDialog
        open={showQa}
        onOpenChange={setShowQa}
        projectId={projectId}
      />

      {/* ── Project management (MAN.3) ─────────────────────────────────── */}
      <ProjectMgmtDialog
        open={showPm}
        onOpenChange={setShowPm}
        projectId={projectId}
      />

      {/* ── Review center (SUP.4 cross-artifact reviews) ───────────────── */}
      <ReviewCenterDialog
        open={showReviews}
        onOpenChange={setShowReviews}
        projectId={projectId}
        initialStatusFilter={reviewInitialFilter}
      />

      {/* ── 批量评审二次确认（防误触一键全过/退回） ────────────────────── */}
      <BulkReviewConfirmDialog
        open={!!bulkConfirm}
        onOpenChange={(next) => !next && setBulkConfirm(null)}
        scopeLabel={bulkConfirm?.label ?? ""}
        status={bulkConfirm?.status ?? "approved"}
        onConfirm={onConfirmBulk}
      />

      {/* ── 用户区 Dialog（与 dashboard 共用） ────────────────────────── */}
      {session && (
        <AccountInfoDialog
          open={accountOpen}
          onOpenChange={setAccountOpen}
          fallbackEmail={session.email}
          fallbackOrgName={session.org_name ?? undefined}
        />
      )}
      <UserSettingsDialog
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        userId={session?.user_id}
        onOpenLLM={onOpenLlm}
      />
      <DesktopLLMSettingsDialog
        open={llmSettingsOpen}
        onOpenChange={setLlmSettingsOpen}
      />
      <LogoutConfirmDialog
        open={logoutOpen}
        onOpenChange={setLogoutOpen}
        emailLabel={session?.email}
      />
      <PipelineRunDialog
        key={runDetailJob ?? "none"}
        open={!!runDetailJob}
        onOpenChange={(next) => !next && setRunDetailJob(null)}
        projectId={activeId}
        jobId={runDetailJob}
        running={running}
        onRerun={onRerun}
        onInspectLayer={onInspectLayer}
      />

      {/* ── 命令面板（Ctrl/Cmd+K） ─────────────────────────────────────── */}
      <CommandPalette
        open={showPalette}
        onClose={() => setShowPalette(false)}
        projects={projects.map((p) => ({ id: p.id, name: p.name }))}
        activeId={activeId}
        files={artifactFiles}
        recentFiles={recentFiles}
        canCancel={running}
        hasSelection={Boolean(selectedFile)}
        notificationsOn={notificationsOn}
        notificationChannel={isDesktop ? "桌面" : "浏览器"}
        onSelectProject={onSelectProject}
        onOpenFile={onOpenFile}
        onGovernance={onGovernance}
        onAction={onPaletteAction}
      />
    </>
  );
}
