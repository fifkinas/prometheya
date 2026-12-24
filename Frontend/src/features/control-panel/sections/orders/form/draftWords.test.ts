import { describe, expect, it } from 'vitest';

import { NOT_SENT_OFFLINE } from '@/api/client';

import { draftStatusWords, isWorthKeeping } from './draftWords';
import type { DraftFields } from './useOrderDraft';

const EMPTY: DraftFields = {
    customer: 'Дніпро',
    external_number: ' ',
    due: '2027-01-31',
    note: '',
    lines: [],
    token: 't',
    files: 1,
};

describe('What is worth a draft («ЗВ-8»)', () => {
    it('is not a form nobody has typed into, its own customer and a term included', () => {
        expect(isWorthKeeping(EMPTY, 'Дніпро')).toBe(false);
        expect(isWorthKeeping({ ...EMPTY, customer: '' }, 'Дніпро')).toBe(false);
    });

    it('is a customer, a line, a number or a note', () => {
        const line = {
            battery_id: 7,
            article: 'PRO-8S4P',
            display_name: null,
            color: null,
            media: null,
            quantity: '',
            made: 0,
        };
        for (const typed of [
            { customer: 'ВІМСАП' },
            { external_number: '12-Д' },
            { note: 'палети' },
            { lines: [line] },
        ]) {
            expect(isWorthKeeping({ ...EMPTY, ...typed }, 'Дніпро')).toBe(true);
        }
    });
});

describe('The line beside «Нове замовлення»', () => {
    const say = (status: Parameters<typeof draftStatusWords>[0]) =>
        draftStatusWords(status, '2026-12-14');

    it('says when it was saved, with the date once it was not today', () => {
        expect(say({ kind: 'saved', at: '2026-12-14T11:40:00+00:00' })).toBe(
            'Чернетку збережено о 13:40',
        );
        expect(say({ kind: 'saved', at: '2026-12-13T11:40:00+00:00' })).toBe(
            'Чернетку збережено 13.12 о 13:40',
        );
        expect(say({ kind: 'saving' })).toBe('Зберігаємо чернетку');
        expect(say({ kind: 'idle' })).toBeNull();
    });

    it('never says «збережено» of a save that did not land, and says where the text is', () => {
        expect(
            say({ kind: 'failed', reason: 'Сервер не відповідає', offline: true, kept: true }),
        ).toBe(
            'Чернетку не збережено: немає звʼязку із сервером. Вона є в цьому браузері й збережеться сама, коли звʼязок повернеться.',
        );
        expect(
            say({ kind: 'failed', reason: 'Чернеток уже 50.', offline: false, kept: true }),
        ).toBe('Чернетку не збережено. Чернеток уже 50. Вона є лише в цьому браузері.');
        expect(
            say({ kind: 'failed', reason: 'Чернеток уже 50.', offline: false, kept: false }),
        ).toBe('Чернетку не збережено. Чернеток уже 50.');
    });

    it('does not ask to repeat what goes by itself («АУ-1»)', () => {
        const line = say({
            kind: 'failed',
            reason: NOT_SENT_OFFLINE,
            offline: true,
            kept: true,
        });
        expect(line).toContain('збережеться сама');
        expect(line).not.toContain('Спробуйте ще раз');
    });
});
