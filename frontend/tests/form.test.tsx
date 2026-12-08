import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import App from "../src/App";
import { queryRequest } from "../src/contracts";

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
