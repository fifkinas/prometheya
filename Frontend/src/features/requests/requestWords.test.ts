import { describe, expect, it } from 'vitest';

import type { WorkerRequest } from '@/api/payments.schema';

import {
    browserName,
    handedLine,
    megabytes,
    moment,
    readersLine,
    refusalOf,
    shortName,
    stateOf,
} from './requestWords';

const row = (over: Partial<WorkerRequest> = {}): WorkerRequest => ({
    id: 1,
    worker_id: 7,
    worker_name: 'Іваненко Олена Петрівна',
    kind: 'bug',
    work_date: null,
    message: 'Екран столу не відповідає.',
    status: 'open',
    created_at: '2026-12-05T14:02:00+02:00',
    resolved_at: null,
    resolved_by_name: null,
    resolution_comment: null,
    ...over,
});

/** A picked file of a given size, without allocating the bytes. */
const sized = (name: string, type: string, bytes: number): File => {
    const f = new File([new Uint8Array(1)], name, { type });
    Object.defineProperty(f, 'size', { value: bytes });
    return f;
};

describe('the words of «Звернення»', () => {
    it('names the readers by post, one or many (D2a)', () => {
        expect(readersLine(['Програміст'])).toBe('Прочитає: Програміст.');
        expect(readersLine(['Директор', 'HR-Менеджер'])).toBe('Прочитають: Директор, HR-Менеджер.');
        expect(readersLine([])).toBe('Зараз цю тему не читає жодна посада.');
    });

    it('tells the moment in Kyiv, whatever zone the stamp carries', () => {
        expect(moment('2026-12-05T12:02:00Z')).toBe('05.12 о 14:02');
        expect(moment(null)).toBe('');
    });

    it('reads the three states of the author list (D8)', () => {
        expect(stateOf(row()).words).toBe('Надіслано 05.12 о 14:02');
        expect(stateOf(row({ seen_at: '2026-12-05T15:10:00+02:00' })).words).toBe(
            'Прочитано 05.12 о 15:10',
        );
        expect(
            stateOf(
                row({
                    seen_at: '2026-12-05T15:10:00+02:00',
                    status: 'resolved',
                    resolved_at: '2026-12-06T16:40:00+02:00',
                }),
            ),
        ).toEqual({ state: 'answered', words: 'Відповідь 06.12 о 16:40' });
    });

    it('names the office person who handed it on, never the author', () => {
        expect(shortName('Шевченко Наталія Миколаївна')).toBe('Шевченко Н. М.');
        expect(
            handedLine(
                row({
                    handed_at: '2026-12-05T09:20:00+02:00',
                    handed_by_name: 'Шевченко Наталія Миколаївна',
                    handed_from: 'other',
                }),
            ),
        ).toBe('Передано програмісту 05.12 о 09:20 — Шевченко Н. М.');
        expect(handedLine(row())).toBeNull();
    });

    it('refuses on the phone what the server would refuse, in its sentences (D6a)', () => {
        expect(refusalOf(sized('IMG_0001.HEIC', 'image/heic', 2_000_000))).toMatch(
            /^Фото у форматі HEIC не приймається\./,
        );
        expect(refusalOf(sized('clip.mp4', 'video/mp4', 68 * 1024 * 1024))).toBe(
            'Відео не надіслано: файл 68 МБ, а можна до 50 МБ. Зніміть коротше відео або додайте фото.',
        );
        expect(refusalOf(sized('photo.jpg', 'image/jpeg', 2_500_000))).toBeNull();
        expect(refusalOf(sized('notes.pdf', 'application/pdf', 1000))).toMatch(
            /^Такий файл не приймається/,
        );
        expect(megabytes(2.4 * 1024 * 1024)).toBe('2,4 МБ');
    });

    it('describes the browser in two words, never the whole user-agent', () => {
        expect(
            browserName(
                'Mozilla/5.0 (Linux; Android 14; SM-X200) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36',
            ),
        ).toBe('Chrome 142, Android 14');
    });
});
