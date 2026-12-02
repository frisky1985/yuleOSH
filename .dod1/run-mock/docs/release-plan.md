# 发布计划（SPL.2）

## 发布范围

- 发布版本：`unversioned`。
- 发布会话：`run-20261202-155741`。
- 范围：本轮流水线产出的全部受控工作产物。

## 发布准则

- 所有硬门禁通过（`worst_gate_status = passed`）方可批准发布。
- 发布清单中的每个文件必须有 SHA256 摘要，摘要不符即拒绝发布。
- 未验证门禁（not-run / stale / skipped）不得被表述为已通过。
- 批准状态只能由人修改，流水线默认「待批准」。

## 发布清单

- 门禁快照：不可用，worst = `not-run`。
- 发布产物：68 个。

| 产物键 | 路径 | SHA256 |
|:---|:---|:---|
| acq1-preparation | docs/acquisition-plan.md | `6d1562ee97cdbf9c4910f74848dba9570c8dd934eae7898c24675fc92f5168b7` |
| acq2-review | docs/supplier-selection.md | `72dadfeedcc0aef6abd221fb7c36d1e46a4bc2bdc0298dc8cdb81e96e0cb5287` |
| acq3-contract | docs/contract-agreement.md | `b49ef38d153fec0bb2b8b3684230807316b0182a6228482e2fff4b720fbaf036` |
| acq4-monitoring | docs/supplier-monitoring-report.md | `c9570a800685bbf4aa1f76b5f5942feb508b52582a56005eda904502dbaba86f` |
| arch-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/arch-review.json | `83d1ecc1284c8168d9f1dca2794452e6997e6c19359c8723f5f1908fdad59599` |
| architecture | /workspace/.dod1/sessions-mock/cbda10cbcb62/architecture.md | `526e2ec62076d248706e17173491a1f3b17632e084b5059d42aa5ce34dbdadc0` |
| c-unit-test | /workspace/.dod1/sessions-mock/cbda10cbcb62/c-unit-test.json | `2558b442e922ef1294fcd9aafc72d61beaf054211ff9374f3defbb4124fbff78` |
| claude-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/claude-review.json | `b2177d0142f9469a67ce32ea53b38505e4d66e8c399016a7084cc113599d0bda` |
| code-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/code-review-unified.json | `fce7623326786f8d916c776ee27751f4f2cf5cabbb510722674243dbc1985727` |
| codegen-deploy | .yuleosh/reports/codegen-deploy.json | `0251331603a94476ab84dc304f2930841e5b3f2eb8c6297a16760223d69ef074` |
| coverage-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/coverage-review.json | `03e6d1e651b9636a66effed3dfa9598e07c784ccf2c7a1ad805343c507c0faf5` |
| development | /workspace/.dod1/sessions-mock/cbda10cbcb62/development-plan.md | `d71b1ccbad2a0748bf95d8d850e4466c973f6d6fb3e0faf0111cf83202262d30` |
| development-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/development-review.json | `97004c2c6fd8aee3ea6c3497887992e2c05e72fcfd4c6b73dd0c64b81fcef7bb` |
| fault-injection | /workspace/.dod1/sessions-mock/cbda10cbcb62/fault-injection-report.md | `a72eaa33ec5e9414e4665aeac1607895ae8821739e6af5e43bd5e2903050b971` |
| hwe1-requirements | docs/hw-requirements.md | `a6c4252f4ed3866dbd8f47ac128e2402679b9f1fe1a54636d6f2be5bb443809b` |
| hwe2-design | docs/hw-design.md | `ec47106a132e61dec9d215bdcb9f7d93866558713e571100d2b53b9d9027c151` |
| hwe3-implementation | docs/hw-implementation-report.md | `24703307646e300da2539d86390a89ad94a89098aa8334eec7a6f72c914811fd` |
| hwe4-review | docs/hw-verification-report.md | `a0aead3b014e6f17b05efbce5dc9183ef384030b559414f3a6f5208ce6644020` |
| integration-test | /workspace/.dod1/sessions-mock/cbda10cbcb62/integration-test.json | `61ae4b6f1b57e3084c91c3c6f7b8b00b68dbe249d407ed959f1d75223d63226a` |
| internal-code-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/internal-code-review.json | `7d4ad7f165be61e73c8ec2bf9216be110d30e8e010fef74719770f9002068344` |
| man1-charter | docs/project-charter.md | `731235025df5cc39cd4c4b53ae6262205b75b132b33fb978a8f3321fb18c9626` |
| man2-requirements | docs/requirements-baseline.md | `0884ca121c89ee0f9124ed335276693f8fcdfe0ada411b6a94364a11ede25719` |
| man3-project | docs/project-plan.md | `de4d7bd4caed61352717f41fb9796af1801cf4070393f0862799a30ed7938e61` |
| man4-quality | docs/quality-management.md | `866105ce882614aa76fd4be649e91024d87609c26d7ef30d52117daf32ddb0fc` |
| measurement | docs/measurement-report.md | `f762a614488e21132fea147c57a1b410852a4f299cb4e5dffa746f7f576f911d` |
| merge-gate | /workspace/.dod1/sessions-mock/cbda10cbcb62/merge-gate-report.json | `7d293c969f6f97c00aec93f5546da946dbd63cdc1071fb952cc6cf51c3d3ee0d` |
| misra-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/misra-review.json | `47910d58308d590246c4ee831d5dba85ea470ed359d6aac569486ef21aedb8f1` |
| mle1-requirements | docs/ml-requirements.md | `2d6cb1f355e16144bb3122527d37cd8eaadd82e5add7703d114ddd41c5bdf825` |
| mle2-approach | docs/ml-approach.md | `dd3cf63787efa049bc104f89419a80ecc550f91f0ca12a38e693d96d9038ee29` |
| mle3-review | docs/ml-training-report.md | `b5729fdc493ec1e67a93b874ffb53d29957a31d8ad51a3ff2c38a4deeeb52b7b` |
| mle4-evaluation | docs/ml-evaluation-report.md | `34577dc6b494e6ca7dd0bc4f70af77cfebd2ec0b97b489b017b941a5d619fc4c` |
| pim1-establishment | docs/process-definition.md | `7841bc6b06703364fa189726c9f9de50c3bfecbb537879697722bd9db27ee5a2` |
| pim2-assessment | docs/process-assessment.md | `dbbe26eb28c7382e42a2d10fb16f387da039feb00cbe647619e4731547613416` |
| pim3-improvement | docs/process-improvement-report.md | `92a061c329a5492f6f9441adfd9c26cbf8eafc023c709c0e02c029524852f580` |
| prd | /workspace/.dod1/sessions-mock/cbda10cbcb62/prd.md | `669b4d886397868673b4745389e85550e37f3c7c680b1158a11ab3067e7b8e7e` |
| prd-review | /workspace/.dod1/sessions-mock/cbda10cbcb62/prd-review.json | `60633e314a8556cba23f2ce1d8708d85bb0be8d38f0f1691f402f41eeefb4398` |
| qemu-verify | /workspace/.dod1/sessions-mock/cbda10cbcb62/qemu-verify.json | `d62af53755e79598465b4cec09008959c4c564c4363554833bd9b49f648db0f3` |
| reu1-assets | docs/reuse-asset-library.md | `ccc201d9ac82352fe22157cea27c0c03975995dd560c0cd7af97f23213e1bed9` |
| reu2-reuse | docs/reuse-report.md | `d0a913fe4c72314a88ccb2487d60e1b2014e70d5878d3dbc47777742e576fb03` |
| review-critical-safety | /workspace/.dod1/sessions-mock/cbda10cbcb62/critical-safety-report.json | `1d13de11f6083ca9540495f5ed1402b5c2b794d877af246631c44b266433b2ce` |
| risk-assessment | docs/risk-report.md | `a2dbe8af2812bc2a0808b7d903f7b71b3836c44d3f8db329d5daa3bc6abef13c` |
| self-test | /workspace/.dod1/sessions-mock/cbda10cbcb62/self-test-report.md | `854b4ab172614263ba83d488847bac07e813e1c7f5fc4b6f5ba18c7527c0cdc5` |
| spec-check | /workspace/.dod1/sessions-mock/cbda10cbcb62/spec-check.json | `edfe4eda86a5605ea7ad79193b36d0614171bcda38eb3e631fe141ef9f28a6b7` |
| spl1-review | docs/tender-plan.md | `f1dbd3e531228a1a818a26d3c408eec12ccc50cfde7ec0d7ecb7ee04d457e25d` |
| sup1-quality | docs/qa-plan.md | `bc0efa8980744fc1713551f394f89f137962ecf77bbd67ac45a7430dad54019e` |
| sup10-change | docs/change-requests.md | `86f50d0536f4d9b10ad8cc30af31d06f3ccabca32a06a0e23925835ebe5f07c7` |
| sup2-review | docs/verification-plan.md | `e7396a2d290686a5015380653a0ebed45d727e8d91a694b3bf94445d8c9fc97d` |
| sup3-review | docs/product-validation.md | `ef054fcd773237fc32a7c0f94a80a4dc9a22f3e26ea075c5538e92406fb20e30` |
| sup4-joint-review | docs/joint-review-report.md | `abc080f753ab949c08e4360323cc8000062f7ac04ff464aab52114a475d32f94` |
| sup5-audit | docs/audit-report.md | `c0e40fea0442e06e52a3439d5ceb01481553c9e9529123c99fba636dcd0f60a1` |
| sup6-evaluation | docs/product-evaluation.md | `98db9c52d46432bd7b605d5e46b16906d6718bbac586719783a379e6cb7660db` |
| sup7-documentation | docs/documentation-plan.md | `40a2b39d3d8c7e12c6ecdb69a4d1d6d37aa386a8533573c433eda42b2c258227` |
| sup8-config | docs/configuration-management.md | `2dd8977b1814e26f16e00004a855d1b49c1d7558b663544d64472efa431a1c15` |
| sup9-problem | docs/known-issues.md | `e6b17ce6392d947ce597ae86edf8e91fd742d35084dd22a0fe96f647c4fc478e` |
| super-analysis | /workspace/.dod1/sessions-mock/cbda10cbcb62/startup-analysis.md | `17bb3355601ef7bd230169d754f1a0a868b04d09a67eccf5062bfa2d58146059` |
| sys-architecture | docs/system-architecture.md | `2eb0303dfc2804423b51d4faa840b521b46e7e03f52032b87d19f4748957f6b1` |
| sys-integration | docs/system-integration.md | `57424da28827a1845ce0ddd712d05afead62370bbb1b929acdd69c1581b7f85e` |
| sys-req-review | .osh/evidence/sys-review.json | `aa9420377a78dba77a054c7b88d96112d6d3020fa63fdccd494107e0035e27a0` |
| sys-requirements | docs/system-requirements.md | `46d99779a15e1705e09f836b5eaa1150e39e2bfdfc295d53ba0def204796dae1` |
| sys-validation | docs/system-validation.md | `d95331e243e32419644ce2a0ffe23742e1a85930aff6d3233504b77e7cd69e5d` |
| sys-verification | docs/system-verification.md | `9a31b0cd2c08ce97c29972f897485cf2e4f077667a9659ffb8788a2ae936d9e5` |
| sys_spec_alignment | /workspace/.dod1/sessions-mock/cbda10cbcb62/sys-spec-alignment.json | `ec6cb0fe718f1d9353ade601d3bc5d1704cf396f7fcd5930013139a4b2c53a81` |
| test-case-gen | /workspace/.dod1/sessions-mock/cbda10cbcb62/test-cases.json | `246e9905e38dd36453f3160bacedf833a26c4d657b0f480399b1af8ba118e2fd` |
| test-codegen | /workspace/.dod1/sessions-mock/cbda10cbcb62/test-codegen.json | `ce400c27eefb70a026c0f4ce55732469c14ee21e730f7dcb04a3132330e7f1e7` |
| test-planning | /workspace/.dod1/sessions-mock/cbda10cbcb62/test-plan.md | `f904f2c2c9aab2a1323b343fc01c5bc2d6eec1725adf96bf75c0489bf3e5a106` |
| test-qualification | /workspace/.dod1/sessions-mock/cbda10cbcb62/test-qualification.json | `69ed3924c8bb0672333d79511175f82ff3bbbba909234af125a18ec8a2626391` |
| val-review | docs/validation-report.md | `24d67dceef61ad303746109a275572e89b9db33341b3a01895f620d7613a673f` |
| verify-loop | /workspace/.dod1/sessions-mock/cbda10cbcb62/verify-loop.json | `9e0d8702f8c10605aef8c0165f83abb2925f67ea046f39749d8d47502b409f14` |

## 批准与归档

- 当前批准状态：待批准。
- 批准记录写入 `docs/release-manifest.yaml` 的 `approval_status` 字段。
- 发布包与清单一并归档，供后续审计复核。
