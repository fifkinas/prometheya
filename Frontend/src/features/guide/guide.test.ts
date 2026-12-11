import { describe, expect, it } from 'vitest';

import { NUMBER_NOT_FOUND, SCREEN_SHOWS_NO_CODE } from '@/features/auth/signInWords';

import {
    ALL_DEVICES,
    GUIDE,
    PAPER_CARDS,
    cardForSentence,
    cardsOf,
    countOfGroup,
    guideCardById,
    hiddenGroups,
    searchGuide,
    visibleGroups,
} from './guide';

describe('the guide source', () => {
    it('has the six steps of a morning and twelve paper cards that all exist', () => {
        expect(cardsOf('start', ALL_DEVICES).map((card) => card.id)).toEqual([
            'start-power',
            'start-screen',
            'start-pc',
            'start-seat',
            'start-scanner',
            'start-work',
        ]);
        expect(PAPER_CARDS).toHaveLength(12);
        expect(new Set(PAPER_CARDS).size).toBe(12);
        for (const id of PAPER_CARDS) expect(guideCardById(id)?.kind).toBe('trouble');
    });

    // Card "В-135" was answered "a": the foreman, no phone numbers.
    it('ends every failure with the foreman and nothing else', () => {
        expect(GUIDE.last).toBe('Не допомогло - покличте бригадира.');
    });

    it('lets every «Не допомогло?» link lead to a card', () => {
        for (const card of GUIDE.cards) {
            for (const next of card.next ?? [])
                expect(guideCardById(next), `${card.id} -> ${next}`).toBeDefined();
        }
    });
});

describe('what a table hides', () => {
    it('hides the printer group on a table with no printer, and says which', () => {
        const devices = { printer: false, pc: false };
        expect(visibleGroups(devices).map((group) => group.id)).not.toContain('printer');
        expect(hiddenGroups(devices).map((group) => group.id)).toEqual(['printer']);
    });

    it('hides the PC step where the printer is not on a PC of its own', () => {
        const steps = cardsOf('start', { printer: true, pc: false }).map((card) => card.id);
        expect(steps).not.toContain('start-pc');
        expect(steps).toHaveLength(5);
    });
});

describe('countOfGroup', () => {
    it('counts steps and cases in their Ukrainian forms', () => {
        expect(countOfGroup('start', 6)).toBe('6 кроків');
        expect(countOfGroup('start', 2)).toBe('2 кроки');
        expect(countOfGroup('start', 1)).toBe('1 крок');
        expect(countOfGroup('printer', 4)).toBe('4 випадки');
        expect(countOfGroup('login', 9)).toBe('9 випадків');
        expect(countOfGroup('login', 21)).toBe('21 випадок');
        expect(countOfGroup('login', 11)).toBe('11 випадків');
    });
});

describe('searchGuide', () => {
    it('finds the printer cards by the words a worker says', () => {
        const hits = searchGuide('не друкує').map((card) => card.id);
        expect(hits.length).toBeGreaterThanOrEqual(3);
        expect(hits).toEqual(expect.arrayContaining(['printer-not-ready', 'printer-pc-off']));
        expect(
            hits.every((id) => guideCardById(id)?.group === 'printer' || id === 'screen-dark'),
        ).toBe(true);
    });

    it('ignores case, apostrophes and punctuation', () => {
        expect(searchGuide("НЕМАЄ ЗВ'ЯЗКУ!").map((card) => card.id)).toContain('screen-no-link');
        expect(searchGuide('немає звʼязку').map((card) => card.id)).toContain('screen-no-link');
    });

    it('needs every long word, and finds nothing for an empty query', () => {
        expect(searchGuide('')).toEqual([]);
        expect(searchGuide('   ')).toEqual([]);
        expect(searchGuide('принтер жирафа')).toEqual([]);
    });

    it('leaves out the cards about a device the table has not', () => {
        const hits = searchGuide('не друкує', { printer: false, pc: false });
        expect(hits.some((card) => card.needs === 'printer')).toBe(false);
    });
});

describe('cardForSentence', () => {
    it('finds the card that quotes a server sentence, with its «…» filled', () => {
        expect(cardForSentence('Стіл «Збирання 1_1» зайнятий')?.cardId).toBe('login-occupied');
        expect(cardForSentence(NUMBER_NOT_FOUND)?.cardId).toBe('login-unknown');
        // «СК-55» E1: the dark screen's sentence opens the code card.
        expect(cardForSentence(SCREEN_SHOWS_NO_CODE)?.cardId).toBe('login-code-failed');
    });

    it('answers null for a sentence no card quotes, and for nothing', () => {
        expect(cardForSentence('Щось зовсім інше')).toBeNull();
        expect(cardForSentence(null)).toBeNull();
        expect(cardForSentence('')).toBeNull();
    });
});
