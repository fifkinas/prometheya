import { render, screen, waitFor } from '@testing-library/react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LabelPreview } from './LabelPreview';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({ staffApi: { previewLabel: vi.fn() } }));

/**
 * The preview is the label: the backend draws this PNG with the same function
 * that builds the bitmap sent to the printer's head. What it must never do is
 * lie — by showing the answer to a request the person has already typed past,
 * or by holding the whole PNG in memory on a tablet nobody reloads for weeks.
 */

let created: string[] = [];
let revoked: string[] = [];

beforeAll(() => {
    URL.createObjectURL = vi.fn(() => {
        const url = `blob:label-${created.length + 1}`;
        created.push(url);
        return url;
    });
    URL.revokeObjectURL = vi.fn((url: string) => {
        revoked.push(url);
    });
});

beforeEach(() => {
    vi.clearAllMocks();
    created = [];
    revoked = [];
    vi.mocked(staffApi.previewLabel).mockResolvedValue({
        blob: new Blob(['png'], { type: 'image/png' }),
        exact: false,
    });
});

const request = (title: string) => ({
    kind: 'battery_spec' as const,
    title,
    lines: [{ label: 'Ємність', value: '15 Ah' }],
});

describe('the live label preview', () => {
    it('asks nothing at all until there is something to draw', async () => {
        render(<LabelPreview request={null} />);

        expect(screen.getByText(/Заповніть картку/)).toBeInTheDocument();
        await waitFor(() => expect(staffApi.previewLabel).not.toHaveBeenCalled());
    });

    it('says what THIS screen is still missing, not what some other one is', () => {
        // One hard-coded sentence — «Заповніть назву і хоча б один рядок» —
        // was shown on three screens that need three different things, and on
        // the battery card it also became untrue: a name alone draws.
        render(<LabelPreview request={null} placeholder="Вкажіть назву батареї" />);

        expect(screen.getByText('Вкажіть назву батареї')).toBeInTheDocument();
    });

    it('draws what it was given', async () => {
        render(<LabelPreview request={request('PRO-6S3P')} />);

        const image = await screen.findByRole('img', { name: /наклейки/ });
        expect(image).toHaveAttribute('src', 'blob:label-1');
        expect(staffApi.previewLabel).toHaveBeenCalledWith(request('PRO-6S3P'));
    });

    it('redraws when a line is edited, and lets go of the picture it replaces', async () => {
        const { rerender } = render(<LabelPreview request={request('PRO-6S3P')} />);
        await screen.findByRole('img', { name: /наклейки/ });

        rerender(<LabelPreview request={request('PRO-12S2P')} />);

        await waitFor(() => expect(staffApi.previewLabel).toHaveBeenCalledTimes(2));
        await waitFor(() =>
            expect(screen.getByRole('img', { name: /наклейки/ })).toHaveAttribute(
                'src',
                'blob:label-2',
            ),
        );
        // Without this the whole PNG stays in memory until the tab closes, and
        // these tablets are not reloaded for weeks.
        expect(revoked).toContain('blob:label-1');
    });

    it('does not redraw when the same request is rebuilt by a render', async () => {
        // The request is an object literal in the caller, so it is a new object
        // on every keystroke elsewhere on the screen. Its contents are the key.
        const { rerender } = render(<LabelPreview request={request('PRO-6S3P')} />);
        await screen.findByRole('img', { name: /наклейки/ });

        rerender(<LabelPreview request={request('PRO-6S3P')} />);
        rerender(<LabelPreview request={request('PRO-6S3P')} />);

        await waitFor(() => expect(staffApi.previewLabel).toHaveBeenCalledTimes(1));
    });

    it('shows the refusal the server wrote rather than swallowing it', async () => {
        // «Текст не вміщається на наклейку» is advice about the values on
        // screen, and the person reading it is the only one who can act on it.
        vi.mocked(staffApi.previewLabel).mockRejectedValue(
            new Error('Текст не вміщається на наклейку'),
        );
        render(<LabelPreview request={request('PRO-6S3P')} />);

        expect(await screen.findByText('Текст не вміщається на наклейку')).toBeInTheDocument();
        expect(screen.queryByRole('img', { name: /наклейки/ })).not.toBeInTheDocument();
    });

    it('lets go of the last picture when the screen closes', async () => {
        const { unmount } = render(<LabelPreview request={request('PRO-6S3P')} />);
        await screen.findByRole('img', { name: /наклейки/ });

        unmount();

        expect(revoked).toContain('blob:label-1');
    });

    it('says the picture is approximate when it imitates the printer font', async () => {
        // «НЛ-1a»: the printer's own letters are proportional, the screen's are
        // not, so margins on paper are not the ones drawn here.
        render(<LabelPreview request={request('PRO-6S3P')} />);
        await screen.findByRole('img', { name: /наклейки/ });

        expect(
            screen.getByText('Перегляд приблизний: у шрифті принтера літери мають різну ширину'),
        ).toBeInTheDocument();
    });

    it('says nothing of the kind when the picture is the sticker itself', async () => {
        vi.mocked(staffApi.previewLabel).mockResolvedValue({
            blob: new Blob(['png'], { type: 'image/png' }),
            exact: true,
        });
        render(<LabelPreview request={request('PRO-6S3P')} />);
        await screen.findByRole('img', { name: /наклейки/ });

        expect(screen.queryByText(/Перегляд приблизний/)).not.toBeInTheDocument();
    });
});
