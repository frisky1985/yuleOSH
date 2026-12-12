import { flattenFiles } from "@/lib/artifact-sections";
import { flattenFiles, resolveArtifactPath, type TreeNode } from "@/lib/artifact-sections";

describe("flattenFiles", () => {
  it("空树返回空数组", () => {
    expect(flattenFiles(null)).toEqual([]);
    expect(flattenFiles(undefined)).toEqual([]);
  });

  it("文件节点返回自身路径", () => {
    const node: TreeNode = { name: "a.c", path: "code/a.c", type: "file" };
    expect(flattenFiles(node)).toEqual(["code/a.c"]);
  });

  it("按 dfs 前序展平嵌套目录", () => {
    const tree: TreeNode = {
      name: "root",
      path: "",
      type: "dir",
      children: [
        {
          name: "requirements",
          path: "requirements",
          type: "dir",
          children: [
            { name: "requirements.md", path: "requirements/requirements.md", type: "file" },
          ],
        },
        {
          name: "code",
          path: "code",
          type: "dir",
          children: [
            { name: "a.c", path: "code/a.c", type: "file" },
            {
              name: "drivers",
              path: "code/drivers",
              type: "dir",
              children: [{ name: "can.c", path: "code/drivers/can.c", type: "file" }],
            },
          ],
        },
      ],
    };

    expect(flattenFiles(tree)).toEqual([
      "requirements/requirements.md",
      "code/a.c",
      "code/drivers/can.c",
    ]);
  });
});

describe("resolveArtifactPath", () => {
  const tree: TreeNode = {
    name: "root", path: "", type: "dir", children: [
      { name: "requirements.md", path: "requirements/requirements.md", type: "file" },
      { name: "can.c", path: "code/drivers/can.c", type: "file" },
      { name: "can.c", path: "design/can.c", type: "file" },
    ],
  };

  it("把流水线绝对路径映射到桌面产物相对路径", () => {
    expect(resolveArtifactPath(tree, "/tmp/project/code/drivers/can.c")).toBe("code/drivers/can.c");
    expect(resolveArtifactPath(tree, "requirements/requirements.md")).toBe("requirements/requirements.md");
  });

  it("唯一文件名可定位，重名或未知文件不猜测", () => {
    expect(resolveArtifactPath(tree, "requirements.md")).toBe("requirements/requirements.md");
    expect(resolveArtifactPath(tree, "can.c")).toBeNull();
    expect(resolveArtifactPath(tree, "missing.md")).toBeNull();
  });
});
