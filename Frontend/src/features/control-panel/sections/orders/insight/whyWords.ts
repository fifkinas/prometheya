import type { WhyCode } from '@/api/orderInsight.api';

/**
 * Why a block of the battery's page has nothing to show («ЗВ-14»), said where
 * its numbers would stand. The server sends a code and never a guess in place
 * of a count; the sentence names what is missing, and what fills it where a
 * person can.
 *
 * One code means different things in different blocks: nobody scanned the
 * article this week (the tempo) is not nobody has made it today (the people).
 */

export type InsightBlock = 'orders' | 'tempo' | 'made' | 'scrap' | 'stock' | 'people';

/** What stands before the sentence of an empty block. */
export const NOT_FORMED = 'Ще не сформовано:';

const BLOCK_WORDS: Record<InsightBlock, Partial<Record<WhyCode, string>>> = {
    orders: {
        not_ordered: 'цього виробу немає в жодному замовленні в роботі.',
    },
    tempo: {
        no_scans:
            'за останні робочі дні цей виріб не сканували на жодному етапі. Темп зʼявиться після перших сканів.',
    },
    made: {},
    scrap: {
        no_scrap: 'за 30 днів брак цього виробу ніхто не відмічав.',
    },
    stock: {
        no_bom: 'у картці немає списку комплектуючих. З ним тут буде видно, на скільки виробів вистачить складу.',
    },
    people: {
        no_scans: 'сьогодні цей виріб ще ніхто не сканував.',
        no_right: 'хто робить виріб, бачить лише завод.',
    },
};

/** A block the server sent no reason for, or a reason this build does not know yet. */
const NO_DATA = 'даних ще немає.';

export function blockWhy(block: InsightBlock, why: WhyCode | null): string {
    return (why && BLOCK_WORDS[block][why]) ?? NO_DATA;
}

/** «Зараз» of one stage of the tempo, in place of a count an hour. */
export function tempoWhy(why: WhyCode | null): string | null {
    if (why === null) return null;
    if (why === 'no_scans') return 'не сканують';
    if (why === 'few_scans') return 'замало сканів';
    return NO_DATA;
}

/** «Норма» of one stage, in place of the norm. */
export function normWhy(why: WhyCode | null): string | null {
    if (why === null) return null;
    if (why === 'no_norm') return 'не задано';
    if (why === 'norm_hidden') return 'бачить завод';
    return NO_DATA;
}
