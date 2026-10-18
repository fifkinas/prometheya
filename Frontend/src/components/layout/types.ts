import type { LucideIcon } from 'lucide-react';

export interface NavItem {
    id: string;
    label: string; // Ukrainian, from reference/strings.md
    icon: LucideIcon;
    permission?: string; // hidden without it (server still enforces)
    /**
     * The lowest rank the section opens for («И-6e»). A door decided by rank,
     * not by a right — «Розподіл» is the shift lead's and up, and its routes
     * refuse everybody below whatever rights they hold.
     */
    minRank?: number;
    /**
     * A count on the label — «скільки тут на мене чекає».
     *
     * Zero and undefined are the same thing and draw nothing: a badge reading
     * «0» is a section announcing that it has nothing to say.
     */
    badge?: number;
    /**
     * Something new happened here that this person has not read («Ю»): an
     * entry of «Нововведення» about this section, newer than their
     * «Прочитано» and than seven days ago. Drawn as the word «нове», never as
     * a count; a badge, when there is one, wins.
     */
    dot?: boolean;
}
