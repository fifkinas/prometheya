import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { instructionsApi, MEDIA_TOO_LARGE } from '@/api/instructions.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import { MediaStrip } from './MediaStrip';

function renderStrip() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <MediaStrip instructionId={7} media={[]} />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

/** A file that says it is `size` bytes without the test allocating them. */
function fileOfSize(name: string, size: number): File {
    const file = new File(['x'], name, { type: 'video/mp4' });
    Object.defineProperty(file, 'size', { value: size });
    return file;
}

beforeEach(() => vi.restoreAllMocks());

describe('MediaStrip', () => {
    it('refuses a file over 50 MB before any request, naming its size', async () => {
        const upload = vi.spyOn(instructionsApi, 'uploadMedia');
        const fetchSpy = vi.spyOn(globalThis, 'fetch');
        renderStrip();

        fireEvent.change(screen.getByLabelText('Файл вкладення'), {
            target: { files: [fileOfSize('shift.mp4', 76_966_502)] },
        });

        expect(await screen.findByRole('alert')).toHaveTextContent(
            `${MEDIA_TOO_LARGE} Цей файл - 73,4 МБ.`,
        );
        expect(upload).not.toHaveBeenCalled();
        expect(fetchSpy).not.toHaveBeenCalled();
    });

    it('sends a file within the limit to the instruction', async () => {
        const upload = vi.spyOn(instructionsApi, 'uploadMedia').mockResolvedValue({
            id: 3,
            instruction_id: 7,
            kind: 'video',
            content_type: 'video/mp4',
            filename: 'shift.mp4',
            bytes: 4_613_734,
            sha256: 'b'.repeat(64),
            has_thumb: true,
            display_order: 1,
            created_at: '2026-09-11T08:00:00+00:00',
        });
        renderStrip();

        const file = fileOfSize('shift.mp4', 4_613_734);
        fireEvent.change(screen.getByLabelText('Файл вкладення'), { target: { files: [file] } });

        await waitFor(() => expect(upload).toHaveBeenCalledWith(7, file));
        expect(screen.queryByRole('alert')).toBeNull();
    });
});
