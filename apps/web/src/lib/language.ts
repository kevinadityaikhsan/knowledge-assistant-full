import { useMe } from "@/lib/auth";
import type { Language } from "@/lib/types";

/** The reader's language for answers and suggested questions, as their account sets it or else their latest answer was in. */
export function useReaderLanguage(): Language {
  return useMe().data?.chat_language ?? "en";
}

/** A document's question in the reader's language. */
export function inLanguage(question: { en: string; id: string }, language: Language): string {
  return language === "id" ? question.id : question.en;
}
