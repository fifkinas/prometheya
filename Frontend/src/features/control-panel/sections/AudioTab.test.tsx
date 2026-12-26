import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import AudioTab from './AudioTab';
import {
    audioApi,
    type AnnouncementPlay,
    type AnnouncementSlot,
    type AudioSettings,
    type RadioStatus,
} from '@/api/audio.api';
import { directorApi } from '@/api/director.api';

vi.mock('@/api/audio.api', async (importOriginal) => {
    // `slotAudioUrl` is left real: the preview test below asserts the URL it
    // builds, and a mocked builder would assert nothing.
    const actual = await importOriginal<typeof import('@/api/audio.api')>();
    return {
        ...actual,
        audioApi: {
            getRadioStatus: vi.fn(),
            playStation: vi.fn(),
            setRadioVolume: vi.fn(),
            addStation: vi.fn(),
            editStation: vi.fn(),
            deleteStation: vi.fn(),
            getSlots: vi.fn(),
            addSlot: vi.fn(),
            editSlot: vi.fn(),
            deleteSlot: vi.fn(),
            voiceSlot: vi.fn(),
            playSlot: vi.fn(),
            getVoices: vi.fn(),
            getSettings: vi.fn(),
            updateSettings: vi.fn(),
            uploadSlotAudio: vi.fn(),
            getPlays: vi.fn(),
            previewText: vi.fn(),
            uploadGong: vi.fn(),
            deleteGong: vi.fn(),
            getQuota: vi.fn(),
        },
    };
});

vi.mock('@/api/director.api', () => ({
    directorApi: { getAudioStatus: vi.fn(), testAudio: vi.fn(), broadcast: vi.fn() },
}));

const STATIONS = [
    { id: 1, name: 'Radio ROKS', stream_url: 'http://roks/hd', sort_order: 0 },
    { id: 2, name: 'Хіт FM', stream_url: 'http://hit/stream', sort_order: 1 },
];

const RADIO_UP: RadioStatus = {
    available: true,
    state: 'play',
    volume: 100,
    stream_url: 'http://roks/hd',
    station_id: 1,
    now_playing: 'Океан Ельзи - Обійми',
    stations: STATIONS,
};

/** What the plant answers today: MPD is on the host, behind a closed port. */
const RADIO_DOWN: RadioStatus = {
    available: false,
    reason: 'Радіосервер недоступний з контейнера. Потрібне правило фаєрвола на сервері.',
    stations: STATIONS,
};

const SLOTS: AnnouncementSlot[] = [
    {
        id: 10,
        time: '10:20',
        text: "Увага! Перерва п'ять хвилин.",
        enabled: true,
        chime: true,
        gain: 140,
        // Reads slower than the rest of the day, so the plant-wide slider no
        // longer decides this row («К-N12»).
        tempo: 85,
        has_audio: true,
        stale: false,
        voice_id: 'voice-7',
        audio_source: 'tts',
        // The row's `updated_at` as a Unix second, which is what the server
        // sends. Different per row on purpose: a URL built from the wrong
        // slot's version would pass an assertion on a single shared number.
        audio_version: 1787961600,
        audio_seconds: 6,
        play_on: null,
        last_play: null,
        missed_today: false,
    },
    {
        id: 11,
        time: '12:30',
        text: 'Обідня перерва.',
        enabled: false,
        chime: false,
        gain: null,
        tempo: null,
        has_audio: false,
        stale: true,
        voice_id: null,
        audio_source: 'tts',
        audio_version: 1787961900,
        audio_seconds: null,
        play_on: null,
        last_play: null,
        missed_today: false,
    },
];

/** A slot holding a recording somebody made themselves, for the tests about those. */
const UPLOADED: AnnouncementSlot = {
    id: 12,
    time: '16:00',
    text: 'Кінець зміни.',
    enabled: true,
    chime: false,
    gain: null,
    tempo: null,
    has_audio: true,
    stale: false,
    voice_id: null,
    audio_source: 'upload',
    audio_version: 1787965200,
    audio_seconds: 40,
    play_on: null,
    last_play: null,
    missed_today: false,
};

const SETTINGS: AudioSettings = {
    voice_id: 'voice-7',
    duck_percent: 10,
    announce_gain: 250,
    speech_tempo: 100,
    custom_gong: false,
    gong_version: 1787958000,
    elevenlabs_configured: true,
};

/** One row of either list, found by something written on it. */
async function row(text: string | RegExp) {
    await screen.findAllByRole('listitem');
    const found = screen
        .getAllByRole('listitem')
        .find((item) =>
            typeof text === 'string'
                ? item.textContent?.includes(text)
                : text.test(item.textContent ?? ''),
        );
    if (!found) throw new Error(`No row containing ${String(text)}`);
    return found;
}

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<AudioTab />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(audioApi.getQuota).mockResolvedValue({
        configured: true,
        known: true,
        character_count: 12_400,
        character_limit: 100_000,
        next_character_count_reset_unix: 1790812800,
        used_percent: 12.4,
        level: 'ok',
    });
    vi.mocked(audioApi.getRadioStatus).mockResolvedValue(RADIO_UP);
    vi.mocked(audioApi.getSlots).mockResolvedValue(SLOTS);
    vi.mocked(audioApi.getSettings).mockResolvedValue(SETTINGS);
    vi.mocked(audioApi.getVoices).mockResolvedValue([{ voice_id: 'voice-7', name: 'Оксана' }]);
    vi.mocked(audioApi.playStation).mockResolvedValue({ status: 'success', message: 'Увімкнено' });
    vi.mocked(audioApi.playSlot).mockResolvedValue({ status: 'success', message: 'Відтворено' });
    vi.mocked(audioApi.voiceSlot).mockResolvedValue({ status: 'success' });
    vi.mocked(audioApi.editSlot).mockResolvedValue({ data: SLOTS[0]!, warning: null });
    vi.mocked(audioApi.addSlot).mockResolvedValue({ data: SLOTS[0]!, warning: null });
    vi.mocked(audioApi.updateSettings).mockResolvedValue({ status: 'success' });
    vi.mocked(audioApi.uploadSlotAudio).mockResolvedValue({
        ...SLOTS[0]!,
        audio_source: 'upload',
        audio_seconds: 40,
    });
    vi.mocked(audioApi.getPlays).mockResolvedValue({ rows: [], has_more: false });
    vi.mocked(audioApi.previewText).mockResolvedValue(new Blob(['mp3'], { type: 'audio/mpeg' }));
    vi.mocked(audioApi.uploadGong).mockResolvedValue({
        status: 'success',
        message: 'Свій гонг завантажено',
    });
    vi.mocked(audioApi.deleteGong).mockResolvedValue({
        status: 'success',
        message: 'Повернуто штатний гонг',
    });
    vi.mocked(directorApi.getAudioStatus).mockResolvedValue([]);
    vi.mocked(directorApi.broadcast).mockResolvedValue({
        status: 'success',
        message: 'Оголошення відтворено в цеху',
    });
});

describe('what the announcements spend at ElevenLabs («К-N14»)', () => {
    it('names the characters a synthesised slot costs, and nothing for an uploaded one', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([SLOTS[0]!, UPLOADED]);
        renderTab();

        // «Увага! Перерва п'ять хвилин.» is 28 characters.
        expect(await row('10:20')).toHaveTextContent('28 символів');
        expect(await row('16:00')).not.toHaveTextContent(/символ/);
    });

    it('draws the quota meter inside «Налаштування звуку»', async () => {
        renderTab();

        const meter = await screen.findByRole('meter', { name: 'Символи ElevenLabs' });
        expect(meter).toHaveAttribute('aria-valuenow', '12.4');
    });
});

describe('the order of the cards', () => {
    it('puts the two ways to say something above the settings, and the radio last', async () => {
        // The owner's order, 28.08.2026: whoever opens «Звук» in a hurry is
        // there to announce something, not to change the station.
        renderTab();

        const headings = (await screen.findAllByRole('heading')).map((h) => h.textContent);

        expect(headings).toEqual([
            'Разове оголошення',
            'Розклад оголошень',
            'Налаштування звуку',
            'Радіо',
            'Гучномовець у цеху',
        ]);
    });

    it('carries the one-off announcement form that used to live on «Огляд»', async () => {
        const user = userEvent.setup();
        renderTab();

        await user.type(
            await screen.findByLabelText('Текст оголошення'),
            'Обід через п’ять хвилин',
        );
        await user.click(screen.getByRole('button', { name: /Колонки/ }));
        await user.click(await screen.findByRole('button', { name: 'Надіслати' }));

        await waitFor(() =>
            expect(directorApi.broadcast).toHaveBeenCalledWith('Обід через п’ять хвилин', 'audio'),
        );
        // The server names the channel; a bare «надіслано» would not say
        // whether the shop heard it or every phone buzzed.
        expect(await screen.findByText('Оголошення відтворено в цеху')).toBeInTheDocument();
    });
});

describe('the radio card', () => {
    it('says which station is on air and offers the other one', async () => {
        renderTab();

        expect(within(await row('Radio ROKS')).getByText('В ефірі')).toBeInTheDocument();
        expect(screen.getByText(/Океан Ельзи/)).toBeInTheDocument();
    });

    it('switches the workshop to another station', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(within(await row('Хіт FM')).getByRole('button', { name: /Грати/ }));

        await waitFor(() => expect(audioApi.playStation).toHaveBeenCalledWith(2));
    });

    it('an unreachable music server explains itself and leaves the rest working', async () => {
        // The real state of the plant until the owner adds the ufw rule. The
        // announcements do not go through MPD, so the schedule below has to
        // keep working — a blank screen here would be a lie about the sound.
        vi.mocked(audioApi.getRadioStatus).mockResolvedValue(RADIO_DOWN);
        renderTab();

        expect(await screen.findByText(/Потрібне правило фаєрвола/)).toBeInTheDocument();
        expect(await screen.findByText("Увага! Перерва п'ять хвилин.")).toBeInTheDocument();

        expect(
            within(await row('Radio ROKS')).getByRole('button', { name: /Грати/ }),
        ).toBeDisabled();
    });
});

describe('the schedule card', () => {
    it('shows the day in order, with the state of each recording', async () => {
        renderTab();

        expect(await screen.findByText('10:20')).toBeInTheDocument();
        expect(screen.getByText('Озвучено')).toBeInTheDocument();
        expect(screen.getByText('Немає запису')).toBeInTheDocument();
        expect(screen.getByText('З гонгом')).toBeInTheDocument();
    });

    it('keeps «Озвучити» in every row and greys out the ones with nothing to do', async () => {
        // It used to be rendered only where it applied, which is what made the
        // switch and the buttons sit at a different distance from the left edge
        // in every row («кнопки и поля гуляют», 29.08.2026). The button stays;
        // what changes is whether it can be pressed.
        renderTab();

        await screen.findByText('10:20');
        expect(screen.getAllByRole('button', { name: 'Озвучити' })).toHaveLength(2);
        expect(
            within(await row("Увага! Перерва п'ять хвилин.")).getByRole('button', {
                name: 'Озвучити',
            }),
        ).toBeDisabled();
        expect(
            within(await row('Обідня перерва.')).getByRole('button', { name: 'Озвучити' }),
        ).toBeEnabled();
    });

    it('records a slot again on request', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(
            within(await row('Обідня перерва.')).getByRole('button', { name: 'Озвучити' }),
        );

        await waitFor(() => expect(audioApi.voiceSlot).toHaveBeenCalledWith(11));
    });

    it('badges a slot holding somebody’s own recording, and leaves «Озвучити» open to it', async () => {
        // The way back to the machine voice — the only one, since the uploaded
        // bytes are not derived from anything the panel can regenerate.
        vi.mocked(audioApi.getSlots).mockResolvedValue([UPLOADED]);
        renderTab();

        const uploaded = await row('Кінець зміни.');
        expect(within(uploaded).getByText('Свій запис · 40 с')).toBeInTheDocument();
        expect(within(uploaded).queryByText('Озвучено')).not.toBeInTheDocument();
        expect(within(uploaded).getByRole('button', { name: 'Озвучити' })).toBeEnabled();
    });

    it('asks before replacing somebody’s own recording with a synthesised one', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([UPLOADED]);
        renderTab();
        const user = userEvent.setup();

        await user.click(
            within(await row('Кінець зміни.')).getByRole('button', { name: 'Озвучити' }),
        );

        expect(await screen.findByText(/Ваш запис зникне/)).toBeInTheDocument();
        expect(audioApi.voiceSlot).not.toHaveBeenCalled();

        await user.click(
            within(screen.getByRole('dialog')).getByRole('button', { name: 'Замінити синтезом' }),
        );

        await waitFor(() => expect(audioApi.voiceSlot).toHaveBeenCalledWith(12));
    });

    it('previews a recording from a same-origin path, so the cookie goes with it', async () => {
        // A cross-origin <audio src> sends no cookie and the route answers 401;
        // an object URL would be refused outright once the plant is on HTTPS,
        // because the CSP has no `media-src` and blob: is not in `default-src`.
        //
        // The `?v=` is this slot's own audio_version. The route answers
        // `no-store`, and Chrome's media cache ignores that for `new Audio()`
        // often enough that ▶ after «Озвучити» replayed the voice that had
        // just been replaced: a changed recording has to be a changed address.
        const play = vi.fn().mockResolvedValue(undefined);
        const created: string[] = [];
        // A class, not `vi.fn()`: the component says `new Audio(...)`, and a
        // mock function is not a constructor.
        class FakeAudio {
            play = play;
            constructor(src: string) {
                created.push(src);
            }
        }
        vi.stubGlobal('Audio', FakeAudio);
        renderTab();
        const user = userEvent.setup();

        await user.click(
            await screen.findByRole('button', { name: /Прослухати оголошення о 10:20/ }),
        );

        expect(created).toEqual(['/api/v1/audio/slots/10/audio?v=1787961600']);
        expect(play).toHaveBeenCalled();
        vi.unstubAllGlobals();
    });

    it('will not play a slot that has no recording', async () => {
        renderTab();

        expect(
            within(await row('Обідня перерва.')).getByRole('button', { name: /Прослухати/ }),
        ).toBeDisabled();
    });

    it('greys out ▶ on the row being re-recorded, and leaves the other rows playable', async () => {
        // The other half of the stale-playback fix. A new URL is no help while
        // «Озвучити» is still running: the bytes at that address are the ones
        // being replaced, so pressing ▶ mid-flight is how the old take got
        // heard and reported. It comes back the moment the recording lands.
        let finish = () => {};
        vi.mocked(audioApi.voiceSlot).mockReturnValue(
            new Promise((resolve) => {
                finish = () => resolve({ status: 'success' });
            }),
        );
        // A recorded slot whose wording has since changed: «Озвучити» is open
        // to it and ▶ has something to play, which is the row this is about.
        vi.mocked(audioApi.getSlots).mockResolvedValue([{ ...SLOTS[0]!, stale: true }, UPLOADED]);
        renderTab();
        const user = userEvent.setup();

        await user.click(
            within(await row("Увага! Перерва п'ять хвилин.")).getByRole('button', {
                name: 'Озвучити',
            }),
        );

        const listen = await screen.findByRole('button', {
            name: 'Прослухати оголошення о 10:20',
        });
        await waitFor(() => expect(listen).toBeDisabled());
        // Only that row: one slot's wait must not stop the rest being heard.
        expect(screen.getByRole('button', { name: 'Прослухати оголошення о 16:00' })).toBeEnabled();

        finish();

        await waitFor(() =>
            expect(
                screen.getByRole('button', { name: 'Прослухати оголошення о 10:20' }),
            ).toBeEnabled(),
        );
    });

    it('switching a slot on does not touch its text', async () => {
        // The common edit by far, and it must not spend an ElevenLabs call:
        // the server only re-records when the words changed.
        renderTab();
        const user = userEvent.setup();

        await user.click(within(await row('Обідня перерва.')).getByRole('switch'));

        await waitFor(() =>
            expect(audioApi.editSlot).toHaveBeenCalledWith(11, {
                time: '12:30',
                text: 'Обідня перерва.',
                enabled: true,
                chime: false,
                gain: null,
                tempo: null,
                play_on: null,
                synthesize: null,
            }),
        );
    });

    it('the toggle carries the slot loudness and speed with it, or the PUT would clear them', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(within(await row("Увага! Перерва п'ять хвилин.")).getByRole('switch'));

        await waitFor(() =>
            expect(audioApi.editSlot).toHaveBeenCalledWith(10, {
                time: '10:20',
                text: "Увага! Перерва п'ять хвилин.",
                enabled: false,
                chime: true,
                gain: 140,
                tempo: 85,
                play_on: null,
                synthesize: null,
            }),
        );
    });

    it('marks the row that overrides the plant-wide loudness, and only it', async () => {
        renderTab();

        expect(
            within(await row("Увага! Перерва п'ять хвилин.")).getByText('Гучність 140%'),
        ).toBeInTheDocument();
        expect(
            within(await row('Обідня перерва.')).queryByText(/Гучність \d+%/),
        ).not.toBeInTheDocument();
    });

    it('sends the loudness typed into the editor as digits', async () => {
        // The owner asked (28.08.2026) to type the loudness percentage as
        // digits, per announcement — not only drag a slider.
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');
        await user.type(within(dialog).getByLabelText('Текст'), 'Перекур');
        fireEvent.change(within(dialog).getByLabelText('Гучність цього оголошення у відсотках'), {
            target: { value: '140' },
        });
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(audioApi.addSlot).toHaveBeenCalledWith({
                time: '10:20',
                text: 'Перекур',
                enabled: false,
                chime: false,
                gain: 140,
                tempo: null,
                play_on: null,
                synthesize: null,
            }),
        );
    });

    it('refuses a loudness outside 100–300 before it reaches the wire', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');
        await user.type(within(dialog).getByLabelText('Текст'), 'Перекур');
        fireEvent.change(within(dialog).getByLabelText('Гучність цього оголошення у відсотках'), {
            target: { value: '99' },
        });

        expect(within(dialog).getByText('Від 100 до 300')).toBeInTheDocument();
        expect(within(dialog).getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(audioApi.addSlot).not.toHaveBeenCalled();
    });

    it('an emptied field hands the slot back to the plant-wide loudness', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 10:20/ }));
        const dialog = screen.getByRole('dialog');
        fireEvent.change(within(dialog).getByLabelText('Гучність цього оголошення у відсотках'), {
            target: { value: '' },
        });
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(audioApi.editSlot).toHaveBeenCalledWith(10, {
                time: '10:20',
                text: "Увага! Перерва п'ять хвилин.",
                enabled: true,
                chime: true,
                gain: null,
                tempo: 85,
                play_on: null,
                synthesize: null,
            }),
        );
    });

    it('marks the row that reads at its own speed, and only it', async () => {
        renderTab();

        expect(
            within(await row("Увага! Перерва п'ять хвилин.")).getByText('Темп 85%'),
        ).toBeInTheDocument();
        expect(
            within(await row('Обідня перерва.')).queryByText(/Темп \d+%/),
        ).not.toBeInTheDocument();
    });

    it('sends the speed typed into the editor as digits', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');
        await user.type(within(dialog).getByLabelText('Текст'), 'Обережно, кран');
        fireEvent.change(within(dialog).getByLabelText('Темп цього оголошення у відсотках'), {
            target: { value: '70' },
        });
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(audioApi.addSlot).toHaveBeenCalledWith({
                time: '10:20',
                text: 'Обережно, кран',
                enabled: false,
                chime: false,
                gain: null,
                tempo: 70,
                play_on: null,
                synthesize: null,
            }),
        );
    });

    it('«Як загальний» hands the slot back to the plant-wide speed', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 10:20/ }));
        const dialog = screen.getByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Як загальний' }));
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(audioApi.editSlot).toHaveBeenCalledWith(10, {
                time: '10:20',
                text: "Увага! Перерва п'ять хвилин.",
                enabled: true,
                chime: true,
                gain: 140,
                tempo: null,
                play_on: null,
                synthesize: null,
            }),
        );
    });

    it('refuses a speed outside 60–110 before it reaches the wire', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');
        await user.type(within(dialog).getByLabelText('Текст'), 'Перекур');
        fireEvent.change(within(dialog).getByLabelText('Темп цього оголошення у відсотках'), {
            target: { value: '111' },
        });

        expect(within(dialog).getByText('Від 60 до 110')).toBeInTheDocument();
        expect(within(dialog).getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        // The test listen carries the same number now, and pressing it is a
        // paid synthesis: a speed the server would refuse must not cost one.
        expect(within(dialog).getByRole('button', { name: 'Прослухати' })).toBeDisabled();
        expect(audioApi.addSlot).not.toHaveBeenCalled();
    });

    it('tells a slot holding an uploaded recording when its speed will apply', async () => {
        // The server exempts an uploaded recording from re-recording, so the
        // sentence about a speed being baked in at once is false exactly here
        // — the row the director is most likely to act on.
        vi.mocked(audioApi.getSlots).mockResolvedValue([UPLOADED]);
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 16:00/ }));
        const dialog = screen.getByRole('dialog');

        expect(
            within(dialog).getByText(/обраний темп почне діяти лише після кнопки/),
        ).toBeInTheDocument();
        expect(within(dialog).queryByText(/озвучує оголошення наново/)).not.toBeInTheDocument();
        // And the test listen says the same thing about itself: it is a
        // synthesis at whatever speed, while the row plays a file nobody here
        // recorded.
        // Anchored on the preview caption's own opening words: the paragraph
        // under the tempo field says the same sentence about the SAVED
        // recording, and an unanchored match cannot tell the two apart.
        expect(
            within(dialog).getByText(/Звучить лише тут.*Ваш запис темп не змінює/),
        ).toBeInTheDocument();
    });

    it('lays each row out on the same grid, so nothing moves from line to line', async () => {
        // The owner, 29.08.2026: «кнопки и поля гуляют». A wrapping flex row
        // sizes every cell to its own contents; shared grid columns are the
        // fix, and the class is the only part of it jsdom can see.
        renderTab();

        expect(await row('10:20')).toHaveClass('grid');
    });

    it('reads a sentence out at this desk before it is ever a slot', async () => {
        // The owner, 29.08.2026: «кнопку прослушивания тестового возле поля текст».
        // Nothing is saved and nothing reaches the workshop.
        const play = vi.fn().mockResolvedValue(undefined);
        class FakeAudio {
            play = play;
            addEventListener = vi.fn();
        }
        vi.stubGlobal('Audio', FakeAudio);
        vi.stubGlobal('URL', {
            ...URL,
            createObjectURL: () => 'blob:preview',
            revokeObjectURL: vi.fn(),
        });
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');
        await user.type(within(dialog).getByLabelText('Текст'), 'Перекур');
        await user.click(within(dialog).getByRole('button', { name: 'Прослухати' }));

        await waitFor(() => expect(audioApi.previewText).toHaveBeenCalledWith('Перекур', null));
        expect(audioApi.addSlot).not.toHaveBeenCalled();
        await waitFor(() => expect(play).toHaveBeenCalled());
        vi.unstubAllGlobals();
    });

    it('listens at the speed typed into the editor, before the slot is saved', async () => {
        // Owner, 12.09.2026:
        // «в общем темпе, но если стоит кастомная скорость — с кастомной».
        // Tuning the slow safety notice used to mean saving it, recording it,
        // listening, and recording it again.
        const play = vi.fn().mockResolvedValue(undefined);
        class FakeAudio {
            play = play;
            addEventListener = vi.fn();
        }
        vi.stubGlobal('Audio', FakeAudio);
        vi.stubGlobal('URL', {
            ...URL,
            createObjectURL: () => 'blob:preview',
            revokeObjectURL: vi.fn(),
        });
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');
        await user.type(within(dialog).getByLabelText('Текст'), 'Перекур');
        fireEvent.change(within(dialog).getByLabelText('Темп цього оголошення у відсотках'), {
            target: { value: '70' },
        });
        await user.click(within(dialog).getByRole('button', { name: 'Прослухати' }));

        await waitFor(() => expect(audioApi.previewText).toHaveBeenCalledWith('Перекур', 70));
        expect(audioApi.addSlot).not.toHaveBeenCalled();
        vi.unstubAllGlobals();
    });

    it('says which speed the test listen will use', async () => {
        // A paid button that does not say what it will do is a button pressed
        // twice: once to find out, once to mean it.
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');

        expect(within(dialog).getByText(/Темп - загальний, 100%/)).toBeInTheDocument();

        fireEvent.change(within(dialog).getByLabelText('Темп цього оголошення у відсотках'), {
            target: { value: '70' },
        });

        expect(within(dialog).getByText(/Темп цього оголошення - 70%/)).toBeInTheDocument();
        expect(within(dialog).queryByText(/Темп - загальний/)).not.toBeInTheDocument();
    });

    it('saves the words without recording them when the switch is turned off', async () => {
        // «Озвучивать или переозвучивать или не озвучивать» (owner,
        // 29.08.2026): a typo in wording nobody will hear differently should
        // not cost a synthesis.
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 10:20/ }));
        const dialog = screen.getByRole('dialog');
        const record = within(dialog).getByRole('switch', { name: /Озвучити після збереження/ });
        // Off to begin with: the text has not been touched, so the standing
        // rule would not record either.
        expect(record).not.toBeChecked();

        await user.clear(within(dialog).getByLabelText('Текст'));
        await user.type(within(dialog).getByLabelText('Текст'), 'Перерва десять хвилин');
        // The rule turned it on by itself the moment the wording changed.
        expect(record).toBeChecked();

        await user.click(record);
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(audioApi.editSlot).toHaveBeenCalledWith(
                10,
                expect.objectContaining({ text: 'Перерва десять хвилин', synthesize: false }),
            ),
        );
    });

    it('attaches a recording of one’s own to a slot that exists', async () => {
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 10:20/ }));
        const file = new File(['bytes'], 'perekur.mp3', { type: 'audio/mpeg' });
        fireEvent.change(screen.getByLabelText('Завантажити свій запис'), {
            target: { files: [file] },
        });

        await waitFor(() =>
            expect(audioApi.uploadSlotAudio).toHaveBeenCalledWith(10, expect.any(File)),
        );
        // The route has no sentence to say, and the panel raised an empty
        // green toast for it until 24.12.2026. The form shows the result.
        expect(await screen.findByText('Зараз звучить ваш запис')).toBeInTheDocument();
        expect(screen.queryAllByRole('status')).toHaveLength(0);
    });

    it('a slot that does not exist yet says why it cannot take a file', async () => {
        // The route addresses a row, and there is no row until it is saved —
        // a greyed-out button with no explanation is the version of this that
        // sends somebody looking for a bug.
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));

        const dialog = screen.getByRole('dialog');
        expect(within(dialog).getByText(/Спочатку збережіть оголошення/)).toBeInTheDocument();
        expect(within(dialog).queryByLabelText('Завантажити свій запис')).not.toBeInTheDocument();
    });

    it('editing the caption of an uploaded recording does not offer to overwrite it', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([UPLOADED]);
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 16:00/ }));
        const dialog = screen.getByRole('dialog');
        await user.type(within(dialog).getByLabelText('Текст'), ' Дякую.');

        // The words changed, and still nothing will be recorded: the text of
        // an uploaded slot is a caption, and the standing rule does not apply.
        expect(
            within(dialog).getByRole('switch', { name: /Озвучити після збереження/ }),
        ).not.toBeChecked();
    });

    it('says so when the words saved and the recording did not', async () => {
        // invariant 29, the other way round: this write DID happen, and the
        // panel must not report a fully saved announcement that will be silent.
        vi.mocked(audioApi.addSlot).mockResolvedValue({
            data: SLOTS[1]!,
            warning: 'Слот збережено, але не озвучено: сервіс синтезу недоступний.',
        });
        renderTab();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        await user.type(screen.getByLabelText('Текст'), 'Перекур');
        // Scoped to the dialog: «Налаштування звуку» has a «Зберегти» too.
        await user.click(
            within(screen.getByRole('dialog')).getByRole('button', { name: 'Зберегти' }),
        );

        expect(await screen.findByText(/не озвучено/)).toBeInTheDocument();
    });
});

describe('what each announcement did («ОГ-1»)', () => {
    const at = new Date('2026-12-24T13:05:00Z');

    beforeEach(() => {
        vi.useFakeTimers({ now: at, shouldAdvanceTime: true });
        window.localStorage.clear();
    });
    afterEach(() => {
        vi.useRealTimers();
    });

    const played = (over: Partial<NonNullable<AnnouncementSlot['last_play']>> = {}) => ({
        at: '2026-12-24T10:20:00+02:00',
        ok: true,
        error: null,
        sink: 'Sync Speaker',
        seconds: 9,
        source: 'schedule' as const,
        previous_sink: 'Sync Speaker',
        ...over,
    });

    it('is a line under the words of its row, red only when it did not sound', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([
            { ...SLOTS[0]!, last_play: played() },
            { ...SLOTS[1]!, enabled: true, has_audio: true, missed_today: true },
        ]);
        renderTab();

        const ok = await screen.findByText('Сьогодні о 10:20 відтворено · 9 с · Sync Speaker');
        expect(ok).toHaveClass('text-ink-muted');
        expect(
            screen.getByText('Сьогодні о 12:30 не відтворено: сервер у цю хвилину не працював.'),
        ).toHaveClass('text-danger');
    });

    it('shows how long a recording of one’s own is', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([UPLOADED]);
        renderTab();

        expect(await row('16:00')).toHaveTextContent('Свій запис · 40 с');
    });

    it('is read again after «У цех», whichever way that ended', async () => {
        vi.mocked(audioApi.playSlot).mockRejectedValue(new Error('Немає пристрою звуку'));
        renderTab();
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

        await user.click(within(await row('10:20')).getByRole('button', { name: /У цех/ }));

        await waitFor(() => expect(audioApi.getSlots).toHaveBeenCalledTimes(2));
        expect(await screen.findByText('Немає пристрою звуку')).toBeInTheDocument();
    });

    it('is read again every minute while the tab is open', async () => {
        renderTab();
        await row('10:20');
        expect(audioApi.getSlots).toHaveBeenCalledTimes(1);

        await vi.advanceTimersByTimeAsync(60_000);

        expect(audioApi.getSlots).toHaveBeenCalledTimes(2);
    });

    const line = (id: number): AnnouncementPlay => ({
        id,
        slot_time: '10:20',
        text: `Запис ${id}`,
        at: '2026-12-24T10:20:00+02:00',
        ok: id !== 60,
        error: id === 60 ? 'Відтворення зависло.' : null,
        sink: 'Sync Speaker',
        seconds: 9,
        source: id === 60 ? 'manual' : 'schedule',
    });

    it('is kept in a folded journal that reads fifty rows at a time', async () => {
        vi.mocked(audioApi.getPlays).mockImplementation((before) =>
            Promise.resolve(
                before === null
                    ? { rows: [line(60), line(59)], has_more: true }
                    : { rows: [line(3)], has_more: false },
            ),
        );
        renderTab();
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        await row('10:20');
        expect(audioApi.getPlays).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: 'Журнал відтворень' }));
        const failed = (await screen.findByText('Запис 60')).closest('tr');
        expect(failed).toHaveTextContent('24.1210:20Запис 60вручнупомилка: Відтворення зависло');

        await user.click(screen.getByRole('button', { name: 'Показати ще 50' }));
        expect(await screen.findByText('Запис 3')).toBeInTheDocument();
        expect(audioApi.getPlays).toHaveBeenLastCalledWith(59);
        expect(screen.queryByRole('button', { name: 'Показати ще 50' })).not.toBeInTheDocument();
    });
});

describe('an announcement for one day («ОГ-2»)', () => {
    beforeEach(() => {
        // 15:05 in Kyiv.
        vi.useFakeTimers({
            now: new Date('2026-12-24T13:05:00Z'),
            shouldAdvanceTime: true,
        });
    });
    afterEach(() => {
        vi.useRealTimers();
    });

    async function newSlot() {
        renderTab();
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        await user.click(await screen.findByRole('button', { name: /Оголошення$/ }));
        const dialog = screen.getByRole('dialog');
        fireEvent.change(within(dialog).getByLabelText('Текст'), { target: { value: 'Вітання' } });
        return { user, dialog };
    }

    it('sounds every day unless somebody says otherwise', async () => {
        const { user, dialog } = await newSlot();

        expect(within(dialog).getByRole('button', { name: 'Щодня' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        expect(audioApi.addSlot).toHaveBeenCalledWith(expect.objectContaining({ play_on: null }));
    });

    it('opens on tomorrow when the time has gone by, and follows the time until chosen', async () => {
        const { user, dialog } = await newSlot();
        // The form opens on 10:20, and it is 15:05.
        await user.click(within(dialog).getByRole('button', { name: 'Один раз' }));
        const day = within(dialog).getByLabelText('Дата оголошення');
        expect(day).toHaveValue('25.12.2026');

        fireEvent.change(within(dialog).getByLabelText('Час'), { target: { value: '16:30' } });
        expect(day).toHaveValue('24.12.2026');

        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));
        expect(audioApi.addSlot).toHaveBeenCalledWith(
            expect.objectContaining({ time: '16:30', play_on: '2026-12-24', enabled: true }),
        );
    });

    it('is on once a day is picked, and says so when somebody switches it off', async () => {
        const { user, dialog } = await newSlot();
        const enabled = within(dialog).getByRole('switch', { name: /Увімкнено/ });
        expect(enabled).not.toBeChecked();

        await user.click(within(dialog).getByRole('button', { name: 'Один раз' }));
        expect(enabled).toBeChecked();
        expect(within(dialog).getByText('Прозвучить один раз і вимкнеться само.')).toBeVisible();

        await user.click(enabled);
        expect(within(dialog).getByText(/^Вимкнене: того дня не прозвучить\./)).toBeVisible();
    });

    it('a played day given a new date sounds again: the date switches it on', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([
            { ...SLOTS[0]!, play_on: '2026-12-23', enabled: false },
        ]);
        renderTab();
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        const found = await row('10:20');
        await user.click(within(found).getByRole('button', { name: 'Змінити оголошення о 10:20' }));
        const dialog = screen.getByRole('dialog');
        const day = within(dialog).getByLabelText('Дата оголошення');

        await user.clear(day);
        await user.type(day, '31.12.2026');
        await user.tab();
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        expect(audioApi.editSlot).toHaveBeenCalledWith(
            SLOTS[0]!.id,
            expect.objectContaining({ play_on: '2026-12-31', enabled: true }),
        );
    });

    it('names a moment that has gone by at the field, and does not save an empty date', async () => {
        const { user, dialog } = await newSlot();
        await user.click(within(dialog).getByRole('button', { name: 'Один раз' }));
        const day = within(dialog).getByLabelText('Дата оголошення');

        await user.clear(day);
        await user.type(day, '24.12.2026');
        expect(within(dialog).getByRole('alert')).toHaveTextContent(
            'Цей час уже минув - оберіть пізніший час або іншу дату.',
        );
        expect(within(dialog).getByRole('button', { name: 'Зберегти' })).toBeDisabled();

        await user.clear(day);
        await user.tab();
        expect(within(dialog).getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        expect(audioApi.addSlot).not.toHaveBeenCalled();
    });

    it('carries its date on the row, and the enable switch sends it back', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([{ ...SLOTS[0]!, play_on: '2026-12-31' }]);
        renderTab();
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        const found = await row('10:20');
        expect(found).toHaveTextContent('Один раз · 31.12');

        await user.click(within(found).getByRole('switch', { name: 'Увімкнено' }));

        // Without it the server would read «every day».
        expect(audioApi.editSlot).toHaveBeenCalledWith(
            10,
            expect.objectContaining({ play_on: '2026-12-31', enabled: false }),
        );
    });

    it('opens in the form on the date it has, and goes back to every day', async () => {
        vi.mocked(audioApi.getSlots).mockResolvedValue([{ ...SLOTS[0]!, play_on: '2026-12-31' }]);
        renderTab();
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 10:20/ }));
        const dialog = screen.getByRole('dialog');
        const day = within(dialog).getByLabelText('Дата оголошення');
        expect(day).toHaveValue('31.12.2026');
        fireEvent.change(within(dialog).getByLabelText('Час'), { target: { value: '16:30' } });
        expect(day).toHaveValue('31.12.2026');

        await user.click(within(dialog).getByRole('button', { name: 'Щодня' }));
        await user.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        expect(audioApi.editSlot).toHaveBeenCalledWith(
            10,
            expect.objectContaining({ time: '16:30', play_on: null, enabled: true }),
        );
    });

    /** Opens the slot of 10:20 as it is saved, and gives its form back. */
    async function editSlot(saved: Partial<AnnouncementSlot>) {
        vi.mocked(audioApi.getSlots).mockResolvedValue([{ ...SLOTS[0]!, ...saved }]);
        renderTab();
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        await user.click(await screen.findByRole('button', { name: /Змінити оголошення о 10:20/ }));
        const dialog = screen.getByRole('dialog');
        const press = (name: string) => user.click(within(dialog).getByRole('button', { name }));
        return { user, dialog, press };
    }

    it.each([false, true])(
        'taken to one day and back to every day, a slot is as it was (on: %s)',
        async (enabled) => {
            const { dialog, press } = await editSlot({ play_on: null, enabled });
            const on = within(dialog).getByRole('switch', { name: /Увімкнено/ });

            await press('Один раз');
            expect(on).toBeChecked();
            // A second press on the same half must not take the day's own
            // switch for somebody's.
            await press('Один раз');
            await press('Щодня');
            await press('Зберегти');

            // Saved «on», a slot that was off would sound every day.
            expect(audioApi.editSlot).toHaveBeenCalledWith(
                10,
                expect.objectContaining({ play_on: null, enabled }),
            );
        },
    );

    it('a played day given a new date and then every day stays off', async () => {
        const { user, dialog, press } = await editSlot({ play_on: '2026-12-23', enabled: false });
        const day = within(dialog).getByLabelText('Дата оголошення');
        await user.clear(day);
        await user.type(day, '31.12.2026');
        await user.tab();
        expect(within(dialog).getByRole('switch', { name: /Увімкнено/ })).toBeChecked();

        await press('Щодня');
        await press('Зберегти');

        expect(audioApi.editSlot).toHaveBeenCalledWith(
            10,
            expect.objectContaining({ play_on: null, enabled: false }),
        );
    });

    it('a switch somebody pressed on one day is kept on the way back', async () => {
        const { user, dialog, press } = await editSlot({ play_on: null, enabled: false });
        const on = within(dialog).getByRole('switch', { name: /Увімкнено/ });
        await press('Один раз');
        await user.click(on);
        await user.click(on);

        await press('Щодня');
        await press('Зберегти');

        expect(audioApi.editSlot).toHaveBeenCalledWith(
            10,
            expect.objectContaining({ play_on: null, enabled: true }),
        );
    });
});

describe('the settings card', () => {
    it('saves both sliders on the button, carrying the voice with it', async () => {
        renderTab();
        const user = userEvent.setup();

        // The card's header is drawn while the settings are still loading;
        // a voice in the list is what says they have arrived.
        await screen.findByRole('button', { name: 'Прослухати Оксана' });
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));

        await waitFor(() =>
            expect(audioApi.updateSettings).toHaveBeenCalledWith('voice-7', 10, 250, 100),
        );
    });

    /**
     * The owner, 28.08.2026: the announcements are too quiet in the workshop,
     * make them at least twice as loud.
     *
     * The slider is a percentage of the recording rather than of anything the
     * synthesiser does, so moving it costs nothing and applies to the seventeen
     * slots already recorded — which is the whole reason it is a playback
     * setting and not a synthesis one.
     */
    it('sends the loudness the slider is left at', async () => {
        renderTab();
        const user = userEvent.setup();

        const slider = await screen.findByLabelText('Гучність оголошень');
        fireEvent.change(slider, { target: { value: '180' } });
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));

        await waitFor(() =>
            expect(audioApi.updateSettings).toHaveBeenCalledWith('voice-7', 10, 180, 100),
        );
    });

    /**
     * The owner, 28.08.2026: he picks a voice, reloads, and it is gone.
     *
     * The row paints a tick the instant it is tapped, so the pick reads as
     * kept — while the only thing that kept it was a «Зберегти» button further
     * down the card, past the ducking slider. Leaving the tab was enough to
     * lose it: an inactive `TabPanel` is unmounted, and the draft went with it.
     */
    it('saves a picked voice on the spot, without any button', async () => {
        vi.mocked(audioApi.getVoices).mockResolvedValue([
            { voice_id: 'voice-7', name: 'Оксана' },
            { voice_id: 'voice-9', name: 'Тарас' },
        ]);
        renderTab();
        const user = userEvent.setup();

        // Exact: the row carries a «Прослухати Тарас» button too, and that one
        // auditions the voice rather than choosing it.
        await user.click(await screen.findByRole('button', { name: 'Тарас' }));

        // Both sliders ride along because all three share one PUT — picking a
        // voice must not quietly reset either of them to a default.
        await waitFor(() =>
            expect(audioApi.updateSettings).toHaveBeenCalledWith('voice-9', 10, 250, 100),
        );
    });

    it('takes the loudness typed as digits beside the slider', async () => {
        // A range input alone cannot land on 137; the owner asked for digits.
        renderTab();
        const user = userEvent.setup();

        await screen.findByRole('button', { name: 'Прослухати Оксана' });
        fireEvent.change(screen.getByLabelText('Гучність оголошень у відсотках'), {
            target: { value: '137' },
        });
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));

        await waitFor(() =>
            expect(audioApi.updateSettings).toHaveBeenCalledWith('voice-7', 10, 137, 100),
        );
    });

    /**
     * The owner, 29.08.2026: «очень бистро читает».
     *
     * Unlike the two sliders above it, the tempo is baked into the mp3 at
     * synthesis — ElevenLabs has no tempo control, so it is an ffmpeg stage in
     * the recording pipeline. Saving it therefore changes what «Озвучити»
     * produces rather than how tonight's announcements sound.
     */
    it('sends the reading speed typed as digits beside its slider', async () => {
        renderTab();
        const user = userEvent.setup();

        await screen.findByRole('button', { name: 'Прослухати Оксана' });
        fireEvent.change(screen.getByLabelText('Темп мовлення у відсотках'), {
            target: { value: '85' },
        });
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));

        await waitFor(() =>
            expect(audioApi.updateSettings).toHaveBeenCalledWith('voice-7', 10, 250, 85),
        );
    });

    it('warns that a new reading speed leaves the existing recordings behind', async () => {
        renderTab();
        const user = userEvent.setup();

        const slider = await screen.findByLabelText('Темп мовлення');
        fireEvent.change(slider, { target: { value: '85' } });
        await user.click(screen.getByRole('button', { name: 'Зберегти налаштування' }));

        // Named by the number saved, not «збережено»: the tempo is the one
        // setting on this card that does not change how tonight sounds.
        expect(await screen.findByText(/Темп мовлення - 85%/)).toBeInTheDocument();
    });

    it('refuses a reading speed outside 60–110 before it reaches the wire', async () => {
        renderTab();

        await screen.findByRole('button', { name: 'Прослухати Оксана' });
        fireEvent.change(screen.getByLabelText('Темп мовлення у відсотках'), {
            target: { value: '40' },
        });

        expect(screen.getByText('Від 60 до 110')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти налаштування' })).toBeDisabled();
        expect(audioApi.updateSettings).not.toHaveBeenCalled();
    });

    it('plays the gong that is actually in force, whichever one that is', async () => {
        const play = vi.fn().mockResolvedValue(undefined);
        const created: string[] = [];
        class FakeAudio {
            play = play;
            constructor(src: string) {
                created.push(src);
            }
        }
        vi.stubGlobal('Audio', FakeAudio);
        renderTab();
        const user = userEvent.setup();

        await screen.findByRole('button', { name: 'Прослухати Оксана' });
        await user.click(screen.getByRole('button', { name: 'Прослухати' }));

        // One address for both answers: the route decides between the uploaded
        // gong and the one in the image, so the button is «what the shop floor
        // hears» rather than «what is in the database». The `?v=` carries the
        // settings' gong_version, for the media-cache reason a slot's ▶ does:
        // an uploaded gong would otherwise play back as the one it replaced.
        expect(created).toEqual(['/api/v1/audio/gong?v=1787958000']);
        vi.unstubAllGlobals();
    });

    it('takes a gong of one’s own, and offers the way back only once there is one', async () => {
        renderTab();

        await screen.findByRole('button', { name: 'Прослухати Оксана' });
        expect(
            screen.queryByRole('button', { name: 'Повернути стандартний' }),
        ).not.toBeInTheDocument();

        const file = new File(['bytes'], 'gong.mp3', { type: 'audio/mpeg' });
        fireEvent.change(screen.getByLabelText('Завантажити свій'), { target: { files: [file] } });

        await waitFor(() => expect(audioApi.uploadGong).toHaveBeenCalledWith(expect.any(File)));
    });

    it('puts the packaged gong back when somebody has replaced it', async () => {
        vi.mocked(audioApi.getSettings).mockResolvedValue({ ...SETTINGS, custom_gong: true });
        renderTab();
        const user = userEvent.setup();

        expect(await screen.findByText('зараз ваш запис')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Повернути стандартний' }));

        await waitFor(() => expect(audioApi.deleteGong).toHaveBeenCalled());
    });

    it('says plainly when the server has no ElevenLabs key', async () => {
        vi.mocked(audioApi.getSettings).mockResolvedValue({
            ...SETTINGS,
            elevenlabs_configured: false,
        });
        renderTab();

        expect(await screen.findByText(/немає ключа ElevenLabs/)).toBeInTheDocument();
        // No key, no point asking the account for its voices.
        expect(audioApi.getVoices).not.toHaveBeenCalled();
    });
});
