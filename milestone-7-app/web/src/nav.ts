// Sidebar hierarchy navigation, built ENTIRELY from the /v1/hierarchy
// payload. The shell knows the shape (levels, nodes with parent pointers);
// it knows NOTHING about what the nodes are — names, order, and depth all
// come from the data. Add a node to hierarchy.json upstream and it appears
// here with zero code changes. That is the O1 test.

import type { HierarchyResponse } from "./api/client.ts";

export interface NavNode {
  id: string;
  name: string;
  level: string;
  depth: number; // 0 = root level; indent in the sidebar
  parentId: string | null;
}

export interface NavModel {
  rootLevel: string | null;
  nodes: NavNode[]; // parents before children (BFS from roots)
}

export function buildNav(hierarchy: HierarchyResponse): NavModel {
  const raw = hierarchy.nodes;
  if (!Array.isArray(raw)) {
    return { rootLevel: hierarchy.root_level, nodes: [] };
  }

  type RawNode = { id: string; name?: string; level?: string; parent?: string | null };
  const byId = new Map<string, RawNode & { children: string[] }>();
  for (const entry of raw) {
    const node = entry as RawNode;
    if (typeof node.id !== "string") continue;
    byId.set(node.id, { ...node, children: [] });
  }
  for (const node of byId.values()) {
    if (typeof node.parent === "string" && byId.has(node.parent)) {
      byId.get(node.parent)!.children.push(node.id);
    }
  }

  const levelOrder = Array.isArray(hierarchy.levels)
    ? new Map(hierarchy.levels.map((l, i) => [String(l), i]))
    : new Map<string, number>();

  const roots = [...byId.values()]
    .filter((n) => n.parent == null || !byId.has(n.parent))
    .sort(
      (a, b) =>
        (levelOrder.get(a.level ?? "") ?? 99) -
          (levelOrder.get(b.level ?? "") ?? 99) || a.id.localeCompare(b.id),
    );

  // BFS from every root so parents always precede children in the list.
  // Deliberate degenerate case: a node inside a parent cycle (a -> b -> a)
  // is neither a root nor reached from one, so it renders NOWHERE. The
  // `seen` guard below is what keeps a cycle from spinning the queue
  // forever — do not "fix" the missing nodes by dropping the guard.
  const nodes: NavNode[] = [];
  const queue = roots.map((r) => ({ node: r, depth: 0 }));
  const seen = new Set<string>();
  while (queue.length > 0) {
    const { node, depth } = queue.shift()!;
    if (seen.has(node.id)) continue;
    seen.add(node.id);
    nodes.push({
      id: node.id,
      name: typeof node.name === "string" ? node.name : node.id,
      level: typeof node.level === "string" ? node.level : "",
      depth,
      parentId: typeof node.parent === "string" ? node.parent : null,
    });
    for (const childId of [...node.children].sort()) {
      const child = byId.get(childId)!;
      queue.push({ node: child, depth: depth + 1 });
    }
  }

  return { rootLevel: hierarchy.root_level, nodes };
}