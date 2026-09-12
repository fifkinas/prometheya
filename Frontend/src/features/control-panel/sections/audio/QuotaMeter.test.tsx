import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { audioApi, type AudioQuota } from '@/api/audio.api';
import QuotaMeter from './QuotaMeter';

vi.mock('@/api/audio.api', () => ({ audioApi: { getQuota: vi.fn() } }));

const DANGER =
    'Символи ElevenLabs майже вичерпані. Синтез нових оголошень зупиниться після вичерпання.';

/** The server's answer with the verdict it would give at this share used. */
function known(count: number, level: 'ok' | 'warning' | 'critical'): AudioQuota {
    return {
        configured: true,
        known: true,
        character_count: count,
        character_limit: 100_000,
        next_character_count_reset_unix: 1790812800,
        used_percent: count / 1000,
        level,
    };
}

function renderMeter() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={queryClient}>
            <QuotaMeter />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('QuotaMeter («К-N14»)', () => {
    it('shows characters used of the allowance, and when it resets', async () => {
        vi.mocked(audioApi.getQuota).mockResolvedValue(known(12_400, 'ok'));
        const { container } = renderMeter();

        const meter = await screen.findByRole('meter', { name: 'Символи ElevenLabs' });
        expect(meter).toHaveAttribute('data-tone', 'success');
        expect(container).toHaveTextContent('12 400 з 100 000 символів');
        expect(container).toHaveTextContent(/ліміт оновиться \d\d\.\d\d/);
        expect(screen.queryByText(DANGER)).not.toBeInTheDocument();
    });

    it('turns amber at 80 % used without raising its voice', async () => {
        vi.mocked(audioApi.getQuota).mockResolvedValue(known(80_000, 'warning'));
        renderMeter();

        expect(await screen.findByRole('meter')).toHaveAttribute('data-tone', 'warning');
        expect(screen.queryByText(DANGER)).not.toBeInTheDocument();
    });

    it('turns red at 95 % and says what happens when it runs out', async () => {
        vi.mocked(audioApi.getQuota).mockResolvedValue(known(95_000, 'critical'));
        renderMeter();

        expect(await screen.findByRole('meter')).toHaveAttribute('data-tone', 'danger');
        expect(screen.getByText(DANGER)).toBeInTheDocument();
    });

    it('says the figure is unknown rather than drawing an old one', async () => {
        vi.mocked(audioApi.getQuota).mockResolvedValue({ configured: true, known: false });
        renderMeter();

        expect(
            await screen.findByText("Немає зв'язку з ElevenLabs — залишок невідомий"),
        ).toBeInTheDocument();
        expect(screen.queryByRole('meter')).not.toBeInTheDocument();
    });

    it('stays away when there is no key — the card already says so', async () => {
        vi.mocked(audioApi.getQuota).mockResolvedValue({ configured: false, known: false });
        const { container } = renderMeter();

        await vi.waitFor(() => expect(audioApi.getQuota).toHaveBeenCalled());
        await vi.waitFor(() => expect(container).toBeEmptyDOMElement());
    });

    it('does not blame ElevenLabs when it was our own server that failed', async () => {
        vi.mocked(audioApi.getQuota).mockRejectedValue(new Error('Забагато запитів'));
        renderMeter();

        expect(
            await screen.findByText('Залишок символів невідомий: Забагато запитів'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/ElevenLabs/)).not.toBeInTheDocument();
    });
});
