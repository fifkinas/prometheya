/**
 * A text matcher for a sentence set in more than one element — the queue
 * sentence «№ 38, № 40», where each order's number is its own `OrderNo`. It
 * finds the innermost element whose whole text is the sentence (a
 * non-breaking space read as a space), so `getByText(sentence('…'))` keeps
 * pinning the words a person reads.
 */
const norm = (text: string | null | undefined): string => (text ?? '').replace(/\s+/g, ' ').trim();

export function sentence(text: string) {
    return (_content: string, element: Element | null): boolean => {
        if (!element || norm(element.textContent) !== text) return false;
        return !Array.from(element.children).some((child) => norm(child.textContent) === text);
    };
}
