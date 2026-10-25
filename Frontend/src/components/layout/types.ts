import type { LucideIcon } from 'lucide-react';

export interface NavItem {
    id: string;
    label: string; // Ukrainian, from reference/strings.md
    icon: LucideIcon;
    permission?: string; // hidden without it (server still enforces)
    /**
     * Hidden WITH this right («КЯ-4»): the section is drawn inside another
     * one for whoever holds it. «Виробництво» stands on its own for a reader
     * of the floor without «Огляд» (a senior), and inside «Огляд» for
     * everybody else — never twice.
     */
    withoutPermission?: string;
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
