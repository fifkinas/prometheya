import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import VoicePicker from './VoicePicker';
import { audioApi, type Voice } from '@/api/audio.api';

vi.mock('@/api/audio.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/audio.api')>();
    return {
        ...actual,
        audioApi: { previewFailure: vi.fn() },
    };
});

const VOICES: Voice[] = [
    { voice_id: 'v1', name: 'Оксана', gender: 'жіночий' },
    { voice_id: 'v2', name: 'Тарас', gender: 'чоловічий' },
    { voice_id: 'v3', name: 'Богдан' },
];

/**
 * jsdom has no media pipeline: `new Audio()` never loads and `play()` is not
 * implemented. This stands in for the element and hands the test the listeners
 * so it can say what the browser did next.
 */
class FakePlayer {
    static last: FakePlayer | null = null;
    listeners: Record<string, (() => void)[]> = {};
    src: string;
    played = 0;
    paused = 0;

    constructor(src: string) {
        this.src = src;
        FakePlayer.last = this;
    }

    addEventListener(event: string, handler: () => void) {
        (this.listeners[event] ??= []).push(handler);
    }

    fire(event: string) {
        for (const handler of this.listeners[event] ?? []) handler();
    }

    play() {
        this.played += 1;
        return Promise.resolve();
    }

    pause() {
        this.paused += 1;
    }
}

beforeEach(() => {
    vi.clearAllMocks();
    FakePlayer.last = null;
    vi.stubGlobal('Audio', FakePlayer);
});

describe('VoicePicker', () => {
    it('shows the gender the account states, and nothing where it states none', () => {
        render(<VoicePicker voices={VOICES} value={null} onChange={vi.fn()} />);

        expect(screen.getByText('жіночий')).toBeInTheDocument();
        expect(screen.getByText('чоловічий')).toBeInTheDocument();
        // «Богдан» has no label on the account; an invented one would be worse.
        expect(screen.getAllByText(/чоловічий|жіночий/)).toHaveLength(2);
    });

    it('narrows the list by name and by gender', async () => {
        render(<VoicePicker voices={VOICES} value={null} onChange={vi.fn()} />);

        await userEvent.type(screen.getByLabelText('Пошук голосу'), 'жіно');

        expect(screen.getByText('Оксана')).toBeInTheDocument();
        expect(screen.queryByText('Тарас')).not.toBeInTheDocument();
    });

    it('auditions a voice at this desk and not in the workshop', async () => {
        render(<VoicePicker voices={VOICES} value={null} onChange={vi.fn()} />);

        await userEvent.click(screen.getByRole('button', { name: 'Прослухати Тарас' }));

        const player = FakePlayer.last;
        expect(player?.src).toBe('/api/v1/audio/voices/v2/preview');
        player?.fire('canplaythrough');
        await waitFor(() => expect(player?.played).toBe(1));
    });

    it('says what the server refused, beside the voice that was refused', async () => {
        vi.mocked(audioApi.previewFailure).mockResolvedValue(
            'Не налаштовано ключ ElevenLabs — прослухати голос неможливо',
        );
        render(<VoicePicker voices={VOICES} value={null} onChange={vi.fn()} />);

        await userEvent.click(screen.getByRole('button', { name: 'Прослухати Оксана' }));
        FakePlayer.last?.fire('error');

        const alert = await screen.findByRole('alert');
        expect(alert).toHaveTextContent('Оксана');
        expect(alert).toHaveTextContent('Не налаштовано ключ ElevenLabs');
    });

    it('choosing a voice is a separate press from hearing it', async () => {
        const onChange = vi.fn();
        render(<VoicePicker voices={VOICES} value={null} onChange={onChange} />);

        await userEvent.click(screen.getByRole('button', { name: 'Прослухати Оксана' }));
        expect(onChange).not.toHaveBeenCalled();

        await userEvent.click(screen.getByText('Оксана'));
        expect(onChange).toHaveBeenCalledWith('v1');
    });

    it('offers nothing to press when the server has no key', () => {
        render(<VoicePicker voices={[]} value={null} onChange={vi.fn()} disabled />);

        expect(screen.getByText(/синтез мовлення не налаштовано/)).toBeInTheDocument();
        expect(screen.getByLabelText('Пошук голосу')).toBeDisabled();
    });

    it('stops a clip that is still playing when another is started', async () => {
        render(<VoicePicker voices={VOICES} value={null} onChange={vi.fn()} />);

        await userEvent.click(screen.getByRole('button', { name: 'Прослухати Оксана' }));
        const first = FakePlayer.last;
        await userEvent.click(screen.getByRole('button', { name: 'Прослухати Тарас' }));

        expect(first?.paused).toBe(1);
        expect(FakePlayer.last).not.toBe(first);
    });
});
