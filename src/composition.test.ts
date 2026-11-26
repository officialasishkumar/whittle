import { describe, expect, it } from "vitest";
import { composition } from "./relay";

describe("composition", () => {
  it("splits an Anthropic request into system, tools, tool calls, tool results and conversation", () => {
    const body = {
      system: [{ type: "text", text: "You are a coding agent. ".repeat(50) }],
      tools: [{ name: "Bash", description: "Run a shell command. ".repeat(40), input_schema: { type: "object" } }],
      messages: [
        { role: "user", content: "Fix the failing test." },
        { role: "assistant", content: [{ type: "tool_use", id: "t1", name: "Bash", input: { command: "pytest -q" } }] },
        { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: "FAILED tests/test_x.py::test_y\n".repeat(30) }] },
      ],
    };
    const p = composition(body, "anthropic");
    expect(p.system).toBeGreaterThan(200);
    expect(p.tools).toBeGreaterThan(150);
    expect(p.tool_results).toBeGreaterThan(200);
    expect(p.tool_calls).toBeGreaterThan(0);
    expect(p.conversation).toBeGreaterThan(0);
  });
});
