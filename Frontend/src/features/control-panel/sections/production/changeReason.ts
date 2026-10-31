const clean = (text: string) => text.trim().replace(/\s+/g, ' ');

/**
 * The reason as ONE text, the way the server stores it: the label, or for
 * the last one («Інше…») the label without its dots and the person's words.
 */
export function composeReason(label: string, isOther: boolean, words: string): string {
    if (!isOther) return label;
    const text = clean(words);
    return text ? `${label.replace(/…$/, '')}: ${text}` : '';
}
