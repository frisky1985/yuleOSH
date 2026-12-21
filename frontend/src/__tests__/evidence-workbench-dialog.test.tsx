import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { TextDecoder as NodeTextDecoder } from "util";
import { EvidenceWorkbenchDialog } from "@/components/desktop/evidence-workbench-dialog";

const BASE = "/api/v1/desktop/projects/p1/workproducts";
const fetchMock = jest.fn();

const WP = {
  id: "wp-1",
  kind: "Requirement",
  title: "需求 A",
  content: "完整正文",
  status: "DRAFT",
  revision: 3,
  metadata: { owner: "alice" },
};

function jsonResponse(body: unknown, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => "application/json" },
    json: async () => body,
  } as unknown as Response);
}

function renderDialog() {
  return render(<EvidenceWorkbenchDialog open onOpenChange={jest.fn()} projectId="p1" />);
}

function installDefaultApi(workproduct = WP) {
  fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = init?.method || "GET";
    if (path === BASE && method === "GET") {
      return jsonResponse({ workproducts: [workproduct], defects: [] });
    }
    if (path === `${BASE}/queue`) return jsonResponse({ queue: [] });
    if (path === `${BASE}/notifications`) return jsonResponse({ notifications: [] });
    if (path === `${BASE}/${workproduct.id}` && method === "GET") {
      return jsonResponse({ workproduct });
    }
    return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
  });
}

function callsTo(suffix: string, method?: string) {
  return fetchMock.mock.calls.filter(([path, options]) =>
    String(path).endsWith(suffix) && (!method || (options?.method || "GET") === method),
  );
}

beforeAll(() => {
  Object.defineProperty(global, "TextDecoder", { value: NodeTextDecoder, configurable: true });
});

beforeEach(() => {
  fetchMock.mockReset();
  (global as unknown as { fetch: jest.Mock }).fetch = fetchMock;
  jest.restoreAllMocks();
});

describe("EvidenceWorkbenchDialog", () => {
  it("异常优先排序，点击队列项可定位并加载对象正文", async () => {
    const second = { ...WP, id: "wp-2", title: "机器异常对象", content: "异常完整正文" };
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const path = String(input);
      if (path === BASE) return jsonResponse({ workproducts: [WP, second] });
      if (path === `${BASE}/queue`) {
        return jsonResponse({
          queue: [
            { key: "REVIEW_PENDING", items: [{ object_id: "wp-1", title: "等待人工评审" }] },
            { key: "CHECK_FAILED", items: [{ object_id: "wp-2", title: "机器异常对象" }] },
          ],
        });
      }
      if (path === `${BASE}/wp-1`) return jsonResponse({ workproduct: WP });
      if (path === `${BASE}/wp-2`) return jsonResponse({ workproduct: second });
      return jsonResponse({ ok: false, error: `未 mock: ${path}` }, 500);
    });
    renderDialog();

    const queue = await screen.findByTestId("exception-queue");
    const machine = within(queue).getByTestId("exception-group-CHECK_FAILED");
    const pending = within(queue).getByTestId("exception-group-REVIEW_PENDING");
    expect(machine.compareDocumentPosition(pending) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.click(await screen.findByTestId("exception-locate-wp-2"));
    expect(await screen.findByDisplayValue("异常完整正文")).toBeInTheDocument();
    expect(screen.getByTestId("workproduct-title")).toHaveValue("机器异常对象");
  });

  it("完整长文编辑保存携带当前 revision，成功后续用新 revision", async () => {
    installDefaultApi();
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === BASE && method === "GET") return jsonResponse({ workproducts: [WP] });
      if (path === `${BASE}/queue`) return jsonResponse({ queue: [] });
      if (path === `${BASE}/wp-1` && method === "GET") return jsonResponse({ workproduct: WP });
      if (path === `${BASE}/wp-1` && method === "PATCH") {
        const body = JSON.parse(String(init?.body));
        return jsonResponse({ workproduct: { ...WP, ...body, revision: 4 } });
      }
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });
    renderDialog();
    const editor = await screen.findByTestId("workproduct-content");
    const longText = "长文起点\n" + "需求与验收标准。\n".repeat(200) + "长文终点";

    fireEvent.change(screen.getByTestId("workproduct-title"), { target: { value: "需求 A 修订" } });
    fireEvent.change(editor, { target: { value: longText } });
    expect(editor).toHaveValue(longText);
    expect(editor).toHaveClass("overflow-y-auto");
    fireEvent.click(screen.getByTestId("workproduct-save"));

    await waitFor(() => expect(callsTo("/wp-1", "PATCH")).toHaveLength(1));
    const [, options] = callsTo("/wp-1", "PATCH")[0];
    expect(JSON.parse(String(options.body))).toEqual({
      expected_revision: 3,
      title: "需求 A 修订",
      content: longText,
      metadata: { owner: "alice" },
    });
    expect(await screen.findByTestId("workproduct-revision")).toHaveTextContent("rev 4");
  });

  it.each([
    ["APPROVED", "review-approve", "人工批准"],
    ["REJECTED", "review-reject", "人工退回"],
  ])("%s 必须填写意见，且仅在 confirm 后提交人工决定", async (decision, buttonId, buttonText) => {
    installDefaultApi();
    const confirmSpy = jest.spyOn(window, "confirm").mockReturnValue(false);
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    const button = screen.getByTestId(buttonId);

    expect(button).toHaveTextContent(buttonText);
    expect(button).toBeDisabled();
    expect(confirmSpy).not.toHaveBeenCalled();
    fireEvent.change(screen.getByTestId("review-comment"), { target: { value: "人工审阅意见" } });
    fireEvent.click(button);
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(callsTo("/wp-1/review", "POST")).toHaveLength(0);

    confirmSpy.mockReturnValue(true);
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === `${BASE}/wp-1/review` && method === "POST") {
        return jsonResponse({ workproduct: { ...WP, status: decision } });
      }
      if (path === BASE && method === "GET") return jsonResponse({ workproducts: [WP] });
      if (path === `${BASE}/queue`) return jsonResponse({ queue: [] });
      if (path === `${BASE}/wp-1`) return jsonResponse({ workproduct: WP });
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });
    fireEvent.click(button);

    await waitFor(() => expect(callsTo("/wp-1/review", "POST")).toHaveLength(1));
    expect(JSON.parse(String(callsTo("/wp-1/review", "POST")[0][1].body))).toEqual({
      expected_revision: 3,
      decision,
      comment: "人工审阅意见",
    });
  });

  it("编辑既有对象时 AI 仅生成新候选 revision，并携带对象与 expected_revision", async () => {
    installDefaultApi();
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fireEvent.click(screen.getByTestId("ai-open"));
    expect(screen.getByTestId("ai-candidate-disclaimer")).toHaveTextContent("AI 仅生成候选");
    // REQ-WP-151：AI 只能起草四类材料，评审结论不得由 AI 生成。
    const aiKinds = Array.from(
      screen.getByTestId("ai-kind").querySelectorAll("option"),
      (option) => (option as HTMLOptionElement).value,
    );
    expect(aiKinds).toEqual(["Requirement", "DesignItem", "CodeChange", "TestCase"]);
    expect(aiKinds).not.toContain("Review");

    fireEvent.change(screen.getByTestId("ai-title"), { target: { value: "AI 修订候选" } });
    fireEvent.change(screen.getByTestId("ai-context"), { target: { value: "项目上下文与约束" } });
    fetchMock.mockImplementationOnce((input: RequestInfo | URL, init?: RequestInit) => {
      expect(String(input)).toBe(`${BASE}/generate`);
      expect(init?.method).toBe("POST");
      return jsonResponse({
        workproduct: {
          ...WP,
          title: "AI 修订候选",
          content: "候选正文",
          revision: 4,
          origin: "AI",
        },
      });
    });
    fireEvent.click(screen.getByTestId("ai-generate"));

    await waitFor(() => expect(callsTo("/generate", "POST")).toHaveLength(1));
    expect(JSON.parse(String(callsTo("/generate", "POST")[0][1].body))).toEqual({
      kind: "Requirement",
      title: "AI 修订候选",
      context: "项目上下文与约束",
      object_id: "wp-1",
      expected_revision: 3,
    });
    expect(await screen.findByTestId("ai-candidate-notice")).toHaveTextContent("候选 rev 4");
    expect(screen.getByTestId("ai-candidate-notice")).toHaveTextContent("未获人工批准");
  });

  it("执行 TestCase 后显示真实状态、exit code、SHA 与 base64 原始日志", async () => {
    const testCase = { ...WP, id: "tc-1", kind: "TestCase", title: "测试用例 1" };
    installDefaultApi(testCase);
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fireEvent.click(screen.getByTestId("tab-tests"));
    fireEvent.change(screen.getByTestId("test-case-id"), { target: { value: "tc-1" } });
    fireEvent.change(screen.getByTestId("test-argv"), {
      target: { value: '["pytest","-q","tests/test_a.py"]' },
    });
    fireEvent.change(screen.getByTestId("test-timeout"), { target: { value: "12" } });

    const stdout = "真实 stdout：失败细节 ✅";
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === `${BASE}/test-runs/execute` && method === "POST") {
        return jsonResponse({ test_run: { id: "run-1", status: "FAILED", exit_code: 7, sha256: "run-sha" } });
      }
      if (path === `${BASE}/test-runs/run-1/raw?stream=stdout`) {
        return jsonResponse({
          encoding: "base64",
          data: Buffer.from(stdout, "utf8").toString("base64"),
          sha256: "stdout-sha",
          size: Buffer.byteLength(stdout),
        });
      }
      if (path === `${BASE}/test-runs/run-1/raw?stream=stderr`) {
        const stderr = "真实 stderr";
        return jsonResponse({
          ok: true,
          stream: "stderr",
          data_base64: Buffer.from(stderr, "utf8").toString("base64"),
          sha256: "stderr-sha",
          size: Buffer.byteLength(stderr),
        });
      }
      if (path === `${BASE}/test-runs/run-1/raw?stream=execution`) {
        return jsonResponse({ encoding: "base64", data: "", sha256: "execution-sha", size: 0 });
      }
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });
    fireEvent.click(screen.getByTestId("test-execute"));

    expect(await screen.findByTestId("test-run-result")).toHaveTextContent("FAILED");
    expect(screen.getByTestId("test-run-result")).toHaveTextContent("exit code 7");
    expect(screen.getByTestId("test-run-result")).toHaveTextContent("run-sha");
    expect(await screen.findByTestId("raw-stdout")).toHaveTextContent(stdout);
    expect(screen.getByTestId("raw-stdout")).toHaveTextContent("stdout-sha");
    expect(screen.getByTestId("raw-stderr")).toHaveTextContent("真实 stderr");
    expect(screen.getByTestId("raw-stderr")).toHaveTextContent("stderr-sha");
    expect(JSON.parse(String(callsTo("/test-runs/execute", "POST")[0][1].body))).toEqual({
      test_case_id: "tc-1",
      argv: ["pytest", "-q", "tests/test_a.py"],
      timeout_s: 12,
    });
  });

  it("签名器不可用时显示 unsigned 与具体原因，不按已签名呈现", async () => {
    const unsigned = {
      ...WP,
      status: "APPROVED",
      reviews: [{
        id: "review-1", decision: "APPROVED", revision: 3,
        decision_signature: { status: "unsigned", unsigned: true, reason: "signing key unavailable" },
      }],
    };
    installDefaultApi(unsigned);
    renderDialog();

    const state = await screen.findByTestId("review-signature-review-1");
    expect(state).toHaveTextContent("unsigned");
    expect(state).toHaveTextContent("signing key unavailable");
    expect(state).not.toHaveTextContent("签名有效");
  });

  it("SIMULATED TestRun 不表述验证完成，缺失覆盖率与静态分析显示未测量", async () => {
    const testCase = { ...WP, id: "tc-1", kind: "TestCase" };
    installDefaultApi(testCase);
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fireEvent.click(screen.getByTestId("tab-tests"));
    fireEvent.change(screen.getByTestId("test-case-id"), { target: { value: "tc-1" } });
    fireEvent.change(screen.getByTestId("test-argv"), { target: { value: '["python","-c","pass"]' } });
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === `${BASE}/test-runs/execute`) {
        return jsonResponse({ test_run: {
          id: "run-sil", status: "PASS", exit_code: 0, sha256: "sha-sil",
          execution_mode: "SIMULATED",
          external_reports: [{ kind: "cobertura", parsed: true, findings_count: 0 }],
        } });
      }
      if (path.includes("/test-runs/run-sil/raw")) {
        return jsonResponse({ encoding: "base64", data: "", sha256: "raw-sha", size: 0 });
      }
      return jsonResponse({ ok: false, error: `未 mock: ${path}` }, 500);
    });
    fireEvent.click(screen.getByTestId("test-execute"));

    const result = await screen.findByTestId("test-run-result");
    expect(result).toHaveTextContent("SIMULATED");
    expect(result).toHaveTextContent("不代表验证完成");
    expect(screen.getByTestId("test-run-view")).not.toHaveTextContent("真实 TestRun");
    expect(screen.getByTestId("coverage-measurement")).toHaveTextContent("未测量");
    expect(screen.getByTestId("static-analysis-measurement")).toHaveTextContent("未测量");
  });

  it("ASPICE 视图显示 SWE1-6/SUP8-10/MAN.3、gaps 与 certification false", async () => {
    installDefaultApi();
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fetchMock.mockImplementationOnce((input: RequestInfo | URL) => {
      expect(String(input)).toBe(`${BASE}/aspice`);
      return jsonResponse({
        coverage: [{ process: "SWE.1", coverage_pct: 80, evidence_count: 2 }],
        gaps: [{ process: "SUP.8", message: "缺少配置基线", object_id: "wp-1" }],
        certification: true,
      });
    });
    fireEvent.click(screen.getByTestId("tab-aspice"));

    const view = await screen.findByTestId("aspice-view");
    await within(view).findByTestId("aspice-row-SWE.1");
    expect(within(view).getAllByTestId(/^aspice-row-/)).toHaveLength(10);
    expect(within(view).getByTestId("aspice-row-SWE.2")).toHaveTextContent("未测量");
    expect(view).toHaveTextContent("SWE.6");
    expect(view).toHaveTextContent("SUP.10");
    expect(view).toHaveTextContent("MAN.3");
    expect(view).toHaveTextContent("缺少配置基线");
    expect(screen.getByTestId("aspice-certification")).toHaveTextContent("certification: false");
  });

  it("ASPICE 过程域可下钻到 BP，无证据 BP 显示「无证据」", async () => {
    installDefaultApi();
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fetchMock.mockImplementationOnce((input: RequestInfo | URL) => {
      expect(String(input)).toBe(`${BASE}/aspice`);
      return jsonResponse({
        scope: ["SWE.1", "SYS.1"],
        process_area_count: 2,
        bp_total: 5,
        bp_with_evidence_total: 1,
        processes: {
          "SWE.1": {
            evidence_count: 1, coverage_pct: 50, bp_count: 2, bp_with_evidence: 1,
            evidence_model: "workproduct",
            evidence_model_label: "受治理对象 + profile 声明文件",
            bps: [
              {
                id: "SWE.1.BP1", title: "识别需求", evidence_count: 1,
                latest_review_status: "APPROVED", missing: false,
              },
              {
                id: "SWE.1.BP2", title: "分析需求", evidence_count: 0,
                latest_review_status: "NO_EVIDENCE", missing: true, gap: "无证据：未找到该 BP 的证据",
              },
            ],
          },
          "SYS.1": {
            evidence_count: 0, bp_count: 3, bp_with_evidence: 0,
            evidence_model: "deferred", evidence_model_label: "证据模型未设计（PRD §1.6.2 暂缓）",
            deferred: true, bps: [],
          },
        },
      });
    });
    fireEvent.click(screen.getByTestId("tab-aspice"));

    const view = await screen.findByTestId("aspice-view");
    fireEvent.click(await within(view).findByTestId("aspice-row-SWE.1"));
    const bp1 = await within(view).findByTestId("aspice-bp-SWE.1.BP1");
    expect(bp1).toHaveTextContent("APPROVED");
    const bp2 = within(view).getByTestId("aspice-bp-SWE.1.BP2");
    expect(bp2).toHaveTextContent("无证据");
    expect(bp2).toHaveTextContent("0");
    // REQ-WP-186：证据模型不同的过程域必须在界面上区分，不能同口径呈现。
    expect(within(view).getByTestId("aspice-model-SWE.1")).toHaveTextContent("受治理对象");
    expect(within(view).getByTestId("aspice-model-SYS.1")).toHaveTextContent("证据模型未设计");
    expect(screen.getByTestId("aspice-summary")).toHaveTextContent("2 个过程域");
    expect(screen.getByTestId("aspice-checks-note")).toHaveTextContent("checks_evaluated: false");
  });

  it("送审调用独立 submit 生命周期并携带 expected_revision", async () => {
    const checkable = { ...WP, status: "MACHINE_CHECKED" };
    installDefaultApi(checkable);
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fetchMock.mockImplementationOnce((input: RequestInfo | URL, init?: RequestInit) => {
      expect(String(input)).toBe(`${BASE}/wp-1/submit`);
      expect(init?.method).toBe("POST");
      return jsonResponse({ workproduct: { ...checkable, status: "READY_FOR_REVIEW" } });
    });

    fireEvent.click(screen.getByTestId("workproduct-submit-review"));

    await waitFor(() => expect(callsTo("/wp-1/submit", "POST")).toHaveLength(1));
    expect(JSON.parse(String(callsTo("/wp-1/submit", "POST")[0][1].body))).toEqual({
      expected_revision: 3,
    });
    expect(callsTo("/wp-1", "PATCH")).toHaveLength(0);
  });

  it("机器校验响应逐条显示真实 findings，且不显示人工批准", async () => {
    installDefaultApi();
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fetchMock.mockImplementationOnce((input: RequestInfo | URL, init?: RequestInit) => {
      expect(String(input)).toBe(`${BASE}/wp-1/machine-check/submit`);
      expect(init?.method).toBe("POST");
      return jsonResponse({
        workproduct: {
          ...WP,
          machine_check: {
            verdict: "CHECK_FAILED",
            revision: 3,
            findings: [
              { code: "MISSING_SECTION", severity: "error", message: "缺少验收标准" },
              { code: "CONTENT_TOO_SHORT", severity: "error", message: "正文不足" },
            ],
          },
        },
      });
    });
    fireEvent.click(screen.getByTestId("machine-check-run"));

    const panel = await screen.findByTestId("machine-check-panel");
    await within(panel).findByText("缺少验收标准");
    expect(panel).toHaveTextContent("正文不足");
    expect(panel).toHaveTextContent("CHECK_FAILED");
    expect(panel).toHaveTextContent("机器校验不是批准");
    expect(JSON.parse(String(callsTo("/wp-1/machine-check/submit", "POST")[0][1].body))).toEqual({
      expected_revision: 3,
    });
  });

  it("SoD 豁免由管理员登记，范围绑定当前对象、修订和作者", async () => {
    const own = { ...WP, created_by: "alice" };
    installDefaultApi(own);
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === `${BASE}/wp-1/sod-exemption` && method === "POST") {
        return jsonResponse({ exemption: { id: "sod-1", approved_by: "admin-1" } }, 201);
      }
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });

    expect(screen.getByTestId("sod-exemption-author")).toHaveValue("alice");
    fireEvent.change(screen.getByTestId("sod-exemption-expires"), {
      target: { value: "2999-01-01T00:00:00+00:00" },
    });
    fireEvent.change(screen.getByTestId("sod-exemption-reason"), {
      target: { value: "组织批准的紧急兼任" },
    });
    fireEvent.click(screen.getByTestId("sod-exemption-register"));

    await waitFor(() => expect(callsTo("/wp-1/sod-exemption", "POST")).toHaveLength(1));
    expect(JSON.parse(String(callsTo("/wp-1/sod-exemption", "POST")[0][1].body))).toEqual({
      expected_revision: 3,
      author_id: "alice",
      reason: "组织批准的紧急兼任",
      expires_at: "2999-01-01T00:00:00+00:00",
    });
    expect(await screen.findByTestId("sod-exemption-notice")).toHaveTextContent("admin-1");
  });

  it("基线详情明确提示冻结人是全部成员作者", async () => {
    const approved = { ...WP, status: "APPROVED" };
    installDefaultApi(approved);
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const path = String(input);
      if (path === `${BASE}/baselines`) {
        return jsonResponse({ baselines: [{ id: "BL-1", title: "R1", members: [{ object_id: "wp-1" }] }] });
      }
      if (path === `${BASE}/baselines/BL-1`) {
        return jsonResponse({ baseline: {
          id: "BL-1", title: "R1", members: [{ object_id: "wp-1", title: "需求 A" }],
          sod_warnings: [{ code: "FREEZER_AUTHORED_ALL_MEMBERS", message: "冻结人是集合内全部成员的作者，请复核职责分离风险。" }],
        } });
      }
      return jsonResponse({ ok: false, error: `未 mock: ${path}` }, 500);
    });

    fireEvent.click(screen.getByTestId("tab-baselines"));
    fireEvent.click(await screen.findByTestId("evidence-baseline-BL-1"));
    expect(await screen.findByTestId("baseline-sod-warning")).toHaveTextContent("全部成员的作者");
  });

  it("基线只能选择人工 APPROVED 成员，创建时冻结其 revision", async () => {
    const approved = { ...WP, status: "APPROVED" };
    installDefaultApi(approved);
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === `${BASE}/baselines` && method === "GET") {
        return jsonResponse({ baselines: [] });
      }
      if (path === `${BASE}/baselines` && method === "POST") {
        return jsonResponse({ baseline: { id: "BL-1", object_type: "Baseline", title: "R1", members: [] } });
      }
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });
    fireEvent.click(screen.getByTestId("tab-baselines"));
    const member = await screen.findByTestId("baseline-member-wp-1");
    expect(member).toHaveTextContent("APPROVED");

    fireEvent.click(member.querySelector("input")!);
    fireEvent.change(screen.getByTestId("evidence-baseline-name"), { target: { value: "R1" } });
    fireEvent.click(screen.getByTestId("evidence-baseline-create"));

    await waitFor(() => expect(callsTo("/baselines", "POST")).toHaveLength(1));
    expect(JSON.parse(String(callsTo("/baselines", "POST")[0][1].body))).toEqual({
      name: "R1",
      title: "R1",
      member_ids: ["wp-1"],
      expected_revisions: { "wp-1": 3 },
    });
  });

  it("审核包显示路径、manifest SHA 与独立复算结果", async () => {
    installDefaultApi();
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fireEvent.click(screen.getByTestId("tab-audit"));
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === `${BASE}/audit-pack` && method === "POST") {
        return jsonResponse({ path: "/tmp/audit.zip", manifest_sha256: "manifest-sha" });
      }
      if (path === `${BASE}/audit-pack/verify` && method === "POST") {
        return jsonResponse({
          valid: false,
          manifest_sha256: "manifest-sha",
          recomputed_sha256: "recomputed-sha",
          message: "成员摘要不一致",
        });
      }
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });

    fireEvent.click(screen.getByTestId("audit-pack-generate"));
    expect(await screen.findByTestId("audit-pack-result")).toHaveTextContent("/tmp/audit.zip");
    expect(screen.getByTestId("audit-pack-result")).toHaveTextContent("manifest-sha");
    fireEvent.click(screen.getByTestId("audit-pack-verify"));

    const verification = await screen.findByTestId("audit-pack-verification");
    expect(verification).toHaveTextContent("复算不一致");
    expect(verification).toHaveTextContent("recomputed-sha");
    expect(verification).toHaveTextContent("完整性校验不构成人工批准");
    expect(JSON.parse(String(callsTo("/audit-pack/verify", "POST")[0][1].body))).toEqual({
      path: "/tmp/audit.zip",
    });
  });

  it("审核页标明权威/投影/校验器/采集器角色，过期投影只重建不回写", async () => {
    const staleProjection = {
      stale: true,
      statement: "对象存储为唯一权威来源",
      roles: [
        { id: "workproduct-store", role: "authority", role_label: "权威", name: "对象存储", path: ".osh/workproducts" },
        { id: "markdown-projection", role: "projection", role_label: "投影", name: "Markdown 矩阵", path: ".osh/projections/workproduct-traceability.md" },
        { id: "trace-checker", role: "checker", role_label: "校验器", name: "追溯校验器", path: "aspice/tools/trace_check.py" },
        { id: "evidence-collector", role: "collector", role_label: "采集器", name: "证据采集器", path: "evidence/compliance.py" },
      ],
      artifacts: [{ path: ".osh/projections/workproduct-traceability.md", stale: true, reasons: ["SOURCE_CHANGED"] }],
    };
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === BASE && method === "GET") return jsonResponse({ workproducts: [WP] });
      if (path === `${BASE}/queue`) return jsonResponse({ queue: [] });
      if (path === `${BASE}/wp-1` && method === "GET") return jsonResponse({ workproduct: WP });
      if (path === `${BASE}/baselines` && method === "GET") return jsonResponse({ baselines: [] });
      if (path === `${BASE}/projections` && method === "GET") return jsonResponse({ projection: staleProjection });
      if (path === `${BASE}/projections` && method === "POST") {
        return jsonResponse({ projection: {
          ...staleProjection, stale: false,
          artifacts: [{ ...staleProjection.artifacts[0], stale: false, reasons: [] }],
        } });
      }
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });
    renderDialog();
    await screen.findByTestId("workproduct-editor");
    fireEvent.click(screen.getByTestId("tab-audit"));

    const view = await screen.findByTestId("projection-view");
    await within(view).findByTestId("projection-role-workproduct-store");
    expect(view).toHaveTextContent("权威");
    expect(view).toHaveTextContent("投影");
    expect(view).toHaveTextContent("校验器");
    expect(view).toHaveTextContent("采集器");
    expect(view).toHaveTextContent("存在过期或不一致的投影");
    expect(view).toHaveTextContent("SOURCE_CHANGED");

    fireEvent.click(screen.getByTestId("projection-refresh"));
    await waitFor(() => expect(callsTo("/projections", "POST")).toHaveLength(1));
    await within(view).findByText("投影与当前对象存储一致");
  });

  it("显示缺口等级和任务通知，影响排除须填理由并保留历史状态", async () => {
    let excluded = false;
    fetchMock.mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method || "GET";
      if (path === BASE) return jsonResponse({ workproducts: [WP] });
      if (path === `${BASE}/queue`) return jsonResponse({ queue: [{
        category: "CHECK_FAILED", object_id: "wp-1", title: "需求 A", level: "BLOCKING",
      }] });
      if (path === `${BASE}/notifications`) return jsonResponse({ notifications: [{
        id: "n1", object_id: "wp-1", message: "证据失效，请人工复核", event_type: "stale",
      }] });
      if (path === `${BASE}/wp-1` && method === "GET") return jsonResponse({ workproduct: WP });
      if (path === `${BASE}/wp-1/trace`) return jsonResponse({ links: [] });
      if (path === `${BASE}/wp-1/events`) return jsonResponse({ events: [] });
      if (path === `${BASE}/wp-1/impact` && method === "GET") return jsonResponse({
        impacted: excluded ? [] : [{ object_id: "wp-2", depth: 1 }],
        excluded: [
          { target_id: "wp-old", reason: "历史理由", actor_id: "reviewer-1", active: false },
          ...(excluded ? [{ target_id: "wp-2", reason: "仅文字变化", actor_id: "reviewer-1", active: true }] : []),
        ],
      });
      if (path === `${BASE}/wp-1/impact/exclusions` && method === "POST") {
        excluded = true;
        return jsonResponse({ exclusion: { target_id: "wp-2" } }, 201);
      }
      return jsonResponse({ ok: false, error: `未 mock: ${method} ${path}` }, 500);
    });
    renderDialog();

    expect(await screen.findByTestId("exception-level-CHECK_FAILED")).toHaveTextContent("BLOCKING");
    expect(screen.getByTestId("notification-n1")).toHaveTextContent("仅打开材料");
    fireEvent.click(screen.getByTestId("tab-trace"));
    expect(await screen.findByTestId("impact-exclusions")).toHaveTextContent("已随新修订失效");

    fireEvent.change(screen.getByLabelText("影响排除对象"), { target: { value: "wp-2" } });
    fireEvent.change(screen.getByLabelText("影响排除理由"), { target: { value: "仅文字变化" } });
    fireEvent.click(screen.getByRole("button", { name: "记录排除" }));

    await waitFor(() => expect(callsTo("/wp-1/impact/exclusions", "POST")).toHaveLength(1));
    expect(JSON.parse(String(callsTo("/wp-1/impact/exclusions", "POST")[0][1].body))).toEqual({
      target_id: "wp-2", reason: "仅文字变化", expected_revision: 3,
    });
    await screen.findByText("当前排除");
    expect(screen.getByTestId("impact-exclusions")).toHaveTextContent("仅文字变化");
    expect(screen.getByTestId("impact-exclusions")).toHaveTextContent("历史理由");
  });
});
