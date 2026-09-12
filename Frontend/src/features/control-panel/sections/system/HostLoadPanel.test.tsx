import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type HostLoad } from '@/api/director.api';
import HostLoadPanel from './HostLoadPanel';

vi.mock('@/api/director.api', () => ({ directorApi: { getHostLoad: vi.fn() } }));

const GB = 1024 ** 3;

const CALM: HostLoad = {
    level: 'ok',
    cpu: { percent: 23, level: 'ok' },
    memory: { percent: 41, level: 'ok', used_bytes: 6.5 * GB, total_bytes: 16 * GB },
    disk: {
        available: true,
        percent: 52,
        level: 'ok',
        used_bytes: 120 * GB,
        total_bytes: 234 * GB,
        scope: 'container',
    },
};

const SENTENCE = 'Сервер працює на межі. Час планувати другий сервер.';

function renderPanel() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={queryClient}>
            <HostLoadPanel />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('HostLoadPanel («К-N13»)', () => {
    it('draws three meters and calls the disk the container’s, not the server’s', async () => {
        vi.mocked(directorApi.getHostLoad).mockResolvedValue(CALM);
        renderPanel();

        const cpu = await screen.findByRole('meter', { name: 'Процесор' });
        expect(cpu).toHaveAttribute('aria-valuenow', '23');
        expect(cpu).toHaveAttribute('data-tone', 'success');
        expect(screen.getByRole('meter', { name: "Оперативна пам'ять" })).toBeInTheDocument();
        expect(screen.getByRole('meter', { name: 'Диск контейнера' })).toBeInTheDocument();
        expect(screen.getByText(/не весь SSD сервера/)).toBeInTheDocument();
        expect(screen.queryByText(SENTENCE)).not.toBeInTheDocument();
    });

    it('colours a warning on its own meter and says nothing louder', async () => {
        vi.mocked(directorApi.getHostLoad).mockResolvedValue({
            ...CALM,
            level: 'warning',
            cpu: { percent: 80, level: 'warning' },
        });
        renderPanel();

        expect(await screen.findByRole('meter', { name: 'Процесор' })).toHaveAttribute(
            'data-tone',
            'warning',
        );
        expect(screen.queryByText(SENTENCE)).not.toBeInTheDocument();
    });

    it('says it is time for a second server when the worst meter is critical', async () => {
        vi.mocked(directorApi.getHostLoad).mockResolvedValue({
            ...CALM,
            level: 'critical',
            memory: { ...CALM.memory, percent: 93, level: 'critical' },
        });
        renderPanel();

        expect(await screen.findByText(SENTENCE)).toBeInTheDocument();
        expect(screen.getByRole('meter', { name: "Оперативна пам'ять" })).toHaveAttribute(
            'data-tone',
            'danger',
        );
    });

    it('calls the disk the server’s once compose mounts the host root', async () => {
        vi.mocked(directorApi.getHostLoad).mockResolvedValue({
            ...CALM,
            disk: {
                available: true,
                percent: 52,
                level: 'ok',
                used_bytes: 120 * GB,
                total_bytes: 234 * GB,
                scope: 'host',
            },
        });
        renderPanel();

        expect(await screen.findByRole('meter', { name: 'Диск сервера' })).toBeInTheDocument();
        expect(screen.queryByText(/не весь SSD сервера/)).not.toBeInTheDocument();
    });

    it('keeps the other two meters and names the mount when the disk cannot be read', async () => {
        vi.mocked(directorApi.getHostLoad).mockResolvedValue({
            ...CALM,
            disk: { available: false, scope: 'host', path: '/hostfs' },
        });
        const { container } = renderPanel();

        expect(await screen.findByRole('meter', { name: 'Процесор' })).toBeInTheDocument();
        expect(screen.getByRole('meter', { name: "Оперативна пам'ять" })).toBeInTheDocument();
        expect(screen.queryByRole('meter', { name: /Диск/ })).not.toBeInTheDocument();
        expect(container).toHaveTextContent('шлях /hostfs недоступний у контейнері');
        expect(container).toHaveTextContent('docker-compose.yml');
    });

    it('names the cause when the server does not answer', async () => {
        vi.mocked(directorApi.getHostLoad).mockRejectedValue(new Error('offline'));
        renderPanel();

        expect(await screen.findByText(/сервер не відповів/)).toBeInTheDocument();
        expect(screen.queryByRole('meter')).not.toBeInTheDocument();
    });
});
