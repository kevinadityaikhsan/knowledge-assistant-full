import { useMe } from "@/lib/auth";
import type { Language } from "@/lib/types";

/** The language the reader chose for every suggested question they are shown. */
export function useReaderLanguage(): Language {
  return useMe().data?.user.suggestion_language ?? "en";
}

/** A document's question in the reader's language. */
export function inLanguage(question: { en: string; id: string }, language: Language): string {
  return language === "id" ? question.id : question.en;
}
