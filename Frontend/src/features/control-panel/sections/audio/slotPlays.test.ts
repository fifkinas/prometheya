import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AnnouncementPlay, AnnouncementSlot } from '@/api/audio.api';

import { defaultDay, isAhead, journalRow, kyivNow, playLine } from './slotPlays';

const NOW = '2026-12-24T15:05';

type LastPlay = NonNullable<AnnouncementSlot['last_play']>;

function play(over: Partial<LastPlay> = {}): LastPlay {
    return {
        at: '2026-12-24T13:45:00.120+02:00',
        ok: true,
        error: null,
        sink: 'Sync Speaker',
        seconds: 40,
        source: 'schedule',
        previous_sink: 'Sync Speaker',
        ...over,
    };
}

function slot(over: Partial<AnnouncementSlot> = {}): AnnouncementSlot {
    return {
        id: 1,
        time: '13:45',
        text: 'Вітання',
        enabled: true,
        chime: false,
        gain: null,
        tempo: null,
        has_audio: true,
        stale: false,
        voice_id: null,
        audio_source: 'upload',
        audio_version: 1,
        audio_seconds: 38,
        play_on: null,
        last_play: null,
        missed_today: false,
        ...over,
    };
}

const FAILED = play({
    ok: false,
    error: 'Немає пристрою звуку - колонка не підключена.',
    sink: null,
    seconds: 0,
});

describe('the line under a slot («ОГ-1»)', () => {
    it.each([
        [
            'played today',
            slot({ last_play: play() }),
            'Сьогодні о 13:45 відтворено · 40 с · Sync Speaker',
        ],
        [
            'played on an earlier day',
            slot({ last_play: play({ at: '2026-12-23T13:45:00+02:00' }) }),
            'Востаннє 23.12 о 13:45 · 40 с · Sync Speaker',
        ],
        ['never played', slot(), 'Ще не відтворювалось.'],
        [
            'on another device than before',
            slot({
                last_play: play({ sink: 'Built-in Audio', previous_sink: 'Sync Speaker' }),
            }),
            'Сьогодні о 13:45 відтворено · 40 с · Built-in Audio · інший пристрій, ніж раніше (було: Sync Speaker)',
        ],
        [
            'the first play there ever was',
            slot({ last_play: play({ previous_sink: null }) }),
            'Сьогодні о 13:45 відтворено · 40 с · Sync Speaker',
        ],
    ])('%s: quiet, in these words', (_name, row, text) => {
        expect(playLine(row, NOW)).toEqual({ tone: 'quiet', text });
    });

    it.each([
        [
            'the last attempt failed',
            slot({ last_play: FAILED }),
            'Помилка сьогодні о 13:45: Немає пристрою звуку - колонка не підключена. Натисніть «У цех», щоб відтворити зараз.',
        ],
        [
            'it failed on an earlier day',
            slot({ last_play: { ...FAILED, at: '2026-12-22T13:45:00+02:00' } }),
            'Помилка 22.12 о 13:45: Немає пристрою звуку - колонка не підключена. Натисніть «У цех», щоб відтворити зараз.',
        ],
        [
            'its minute went by unplayed',
            slot({
                time: '14:25',
                missed_today: true,
                last_play: play({ at: '2026-12-23T14:25:00+02:00' }),
            }),
            'Сьогодні о 14:25 не відтворено: сервер у цю хвилину не працював.',
        ],
    ])('%s: red, and the words say it too', (_name, row, text) => {
        expect(playLine(row, NOW)).toEqual({ tone: 'danger', text });
    });

    it('a play by hand after the missed minute is the newer news', () => {
        const row = slot({
            time: '14:25',
            missed_today: true,
            last_play: play({ at: '2026-12-24T14:40:00+02:00', source: 'manual' }),
        });

        expect(playLine(row, NOW).text).toBe('Сьогодні о 14:40 відтворено · 40 с · Sync Speaker');
    });
});

describe('the line of a slot for one day («ОГ-2»)', () => {
    it('says it played and went off by itself', () => {
        const row = slot({
            play_on: '2026-12-23',
            enabled: false,
            last_play: play({ at: '2026-12-23T13:45:01+02:00' }),
        });

        expect(playLine(row, NOW)).toEqual({
            tone: 'quiet',
            text: 'Відтворено 23.12 о 13:45 · вимкнено після відтворення',
        });
    });

    it('a trial before its moment is not the announcement', () => {
        const row = slot({
            play_on: '2026-12-31',
            last_play: play({ at: '2026-12-24T12:00:00+02:00', source: 'manual' }),
        });

        expect(playLine(row, NOW).text).toBe('Сьогодні о 12:00 відтворено · 40 с · Sync Speaker');
    });

    it.each([
        ['nothing played', null],
        ['only a trial played', play({ at: '2026-12-23T12:00:00+02:00', source: 'manual' })],
        ['it failed', { ...FAILED, at: '2026-12-23T13:45:00+02:00' }],
    ])('the date went by and %s', (_name, last) => {
        expect(playLine(slot({ play_on: '2026-12-23', last_play: last }), NOW)).toEqual({
            tone: 'danger',
            text: '23.12 о 13:45 не відтворено - дата минула',
        });
    });

    it('a trial after it sounded does not turn a played day red', () => {
        const row = slot({
            play_on: '2026-12-23',
            enabled: false,
            last_play: play({ at: '2026-12-24T12:00:00+02:00', source: 'manual', ok: false }),
        });

        expect(playLine(row, NOW).text).toMatch(/^Помилка сьогодні о 12:00/);
        expect(playLine(slot({ play_on: '2026-12-23', enabled: false }), NOW)).toEqual({
            tone: 'quiet',
            text: 'Ще не відтворювалось.',
        });
    });

    it('missed on its own day, it does not blame the server alone', () => {
        const row = slot({ play_on: '2026-12-24', time: '14:25', missed_today: true });

        expect(playLine(row, NOW)).toEqual({
            tone: 'danger',
            text: 'Сьогодні о 14:25 не відтворено: сервер не працював або запису ще не було.',
        });
    });

    it('on its own day a failure still says what to press', () => {
        const row = slot({ play_on: '2026-12-24', last_play: FAILED });

        expect(playLine(row, NOW).text).toMatch(/^Помилка сьогодні о 13:45: .*«У цех»/);
    });
});

describe('the day «Один раз» opens on', () => {
    it.each([
        ['15:06', '2026-12-24'],
        ['15:05', '2026-12-25'],
        ['10:20', '2026-12-25'],
    ])('%s -> %s', (time, day) => {
        expect(defaultDay(time, NOW)).toBe(day);
    });

    it('walks over the end of the year', () => {
        expect(defaultDay('08:00', '2026-12-31T09:00')).toBe('2027-01-01');
    });

    it('a moment counts as ahead only while its minute has not come', () => {
        expect(isAhead('2026-12-24', '15:05', NOW)).toBe(false);
        expect(isAhead('2026-12-24', '15:06', NOW)).toBe(true);
    });
});

describe('the clock is the plant’s', () => {
    afterEach(() => {
        vi.useRealTimers();
    });

    it('whatever the browser believes', () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-12-24T22:30:00Z'));

        expect(kyivNow()).toBe('2026-12-25T00:30');
    });
});

describe('a row of the journal', () => {
    const row: AnnouncementPlay = {
        id: 5,
        slot_time: '13:45',
        text: 'Вітання',
        at: '2026-12-24T13:45:00+02:00',
        ok: true,
        error: null,
        sink: 'Sync Speaker',
        seconds: 40,
        source: 'schedule',
    };

    it('says the day, the start, what started it and how it ended', () => {
        expect(journalRow(row)).toEqual({
            day: '24.12',
            clock: '13:45',
            text: 'Вітання',
            source: 'за розкладом',
            outcome: 'відтворено',
            device: 'Sync Speaker',
        });
    });

    it('carries sixty characters of a long text, and the cause of a failure', () => {
        const shown = journalRow({
            ...row,
            text: 'а'.repeat(61),
            ok: false,
            error: 'Аудіосистема сервера відхилила відтворення.',
            sink: null,
            source: 'manual',
        });

        expect(shown.text).toBe(`${'а'.repeat(60)}…`);
        expect(shown.source).toBe('вручну');
        expect(shown.outcome).toBe('помилка: Аудіосистема сервера відхилила відтворення');
        expect(shown.device).toBe('-');
    });
});
