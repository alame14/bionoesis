import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import App from "../src/App";
import { capabilities, mode, queryRequest } from "../src/contracts";
import { ExperimentForm, initial } from "../src/components/ExperimentForm";

test("presets only replace protein and question; initial workspace contains no result", async () => {
  const user = userEvent.setup();
  render(<App />);
  const preset = screen.getByLabelText("Question preset");
  expect(screen.getByLabelText("Protein")).toHaveValue("ANXA2");
  expect(screen.getByRole("button", { name: "Download JSON" })).toBeDisabled();
  await user.selectOptions(preset, "Angiogenesis");
  expect(screen.getByLabelText("Question", { exact: true })).toHaveValue("What is the role of ANXA2 in angiogenesis?");
  await user.click(screen.getByRole("radio", { name: /direct/i }));
  expect(preset).toHaveValue("Angiogenesis");
  expect(screen.queryByLabelText("Publication limit")).toBeNull();
  await user.type(screen.getByLabelText("Protein"), "X");
  expect(preset).toHaveValue("");
  await user.selectOptions(preset, "Fibrinolysis");
  expect(screen.getByLabelText("Protein")).toHaveValue("ANXA2");
  expect(screen.getByRole("radio", { name: /direct/i })).toBeChecked();
});

test("request validation preserves valid Unicode and rejects coercion and administrative fields", () => {
  const request = { protein: "X", question: "🧬".repeat(4000) };
  expect(queryRequest.parse(request).question).toBe(request.question);
  for (const changes of [{ question: " " }, { question: "\ud800" }, { limit: "10" }, { timeout: 1 },
    { max_tokens: 4097 }, { protein: "x".repeat(129) }]) {
    expect(queryRequest.safeParse({ ...request, ...changes }).success).toBe(false);
  }
});

const caps = capabilities.parse({
  api_version: "1", result_schema_version: "1.0", software_version: "test",
  modes: mode.options.map(mode => ({ mode, sources: [] })), languages: ["en", "fr", "auto"],
  default_model: "default-model", allowed_models: ["default-model", "alternate-model"], model_availability: "not_checked",
  max_concurrent_experiments: 1, queue_enabled: false,
  streaming: { available: true, media_type: "application/x-ndjson", events: [] }, request_schema: {},
  parameter_applicability: { limit: ["document", "hybrid"], top_k: ["document", "hybrid"], abstracts_only: ["document", "hybrid"] },
});

test.each(mode.options)("submits only options applicable to %s", async mode => {
  const user = userEvent.setup();
  const run = vi.fn();
  const common = { protein: "TEST", question: "Synthetic question?", mode, language: "fr" as const, max_tokens: 96 };
  const documentary = { limit: 3, top_k: 2, abstracts_only: true };
  const applies = mode === "document" || mode === "hybrid";
  const props = { change: vi.fn(), stop: vi.fn(), run, capabilities: caps, ready: true, active: false, stopping: false };
  const draft = { ...initial, ...common, ...documentary, ...(applies && { model: "alternate-model" }) };
  const { rerender } = render(<ExperimentForm {...props} draft={draft} />);
  expect(screen.getByRole("option", { name: "Server default (default-model)" })).toBeInTheDocument();
  expect(screen.getByLabelText("Model")).toHaveValue(applies ? "alternate-model" : "");
  await user.click(screen.getByText("Advanced options"));
  for (const label of ["Publication limit", "Top passages (top_k)", "Abstracts only"]) {
    if (applies) expect(screen.getByLabelText(label)).toBeVisible();
    else expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
  }
  const submit = screen.getByRole("button", { name: "Run experiment" });
  await user.click(submit);
  expect(run).toHaveBeenCalledExactlyOnceWith(applies ? { ...common, model: "alternate-model", ...documentary } : common);
  rerender(<ExperimentForm {...props} draft={{ ...draft, model: "not-allowed" }} />);
  expect(submit).toBeDisabled();
});
