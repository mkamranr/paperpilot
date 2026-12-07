import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { PrefsProvider } from "@/i18n/I18nProvider";
import type { Citation, Segment } from "@/types/api";
import { AnswerView } from "./AnswerView";

const cite: Citation = {
  number: 1, marker: "P1", chunk_id: "c", document_id: "d", filename: "contract.pdf",
  page_start: 8, page_end: 8, quote: "The notice period is thirty (30) days.",
  bboxes: [{ page: 8, bbox: [10, 10, 100, 20] }], from_ocr: false, low_ocr_confidence: false,
};
const segments: Segment[] = [
  { text: "The notice period is 30 days.", kind: "fact", citations: [1], issues: [], new_line: false },
  { text: "Salary is AED 18,000.", kind: "fact", citations: [1], issues: ["numbers_not_in_source:18000"], new_line: false },
  { text: "The employer is a bank.", kind: "unsupported", citations: [], issues: [], new_line: false },
  { text: "General note: this is common.", kind: "general", citations: [], issues: [], new_line: true },
];

describe("AnswerView", () => {
  it("marks unsupported and unverified sentences and opens citations", async () => {
    const onOpen = vi.fn();
    render(
      <PrefsProvider>
        <AnswerView segments={segments} citations={[cite]} onOpen={onOpen} />
      </PrefsProvider>,
    );
    expect(screen.getByText("The employer is a bank.")).toHaveAttribute("title", expect.stringContaining("Not found in your documents"));
    expect(screen.getByText("Salary is AED 18,000.")).toHaveAttribute("title", expect.stringContaining("doesn't appear"));
    expect(screen.getByText("General note: this is common.")).toHaveAttribute("data-kind", "general");
    expect(screen.getByText(/contract\.pdf/)).toBeInTheDocument();
    await userEvent.click(screen.getAllByTestId("citation-chip")[0]);
    expect(onOpen).toHaveBeenCalledWith(cite);
  });
});
