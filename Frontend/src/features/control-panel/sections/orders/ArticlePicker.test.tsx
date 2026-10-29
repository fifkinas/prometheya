import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import ArticlePicker from './ArticlePicker';
import { ordersApi } from '@/api/orders.api';
import { orderArticle } from '@/test/orders';

vi.mock('@/api/orders.api', () => ({ ordersApi: { articles: vi.fn() } }));

describe('ArticlePicker colours («Ж-8»)', () => {
    it('draws each article with the dot of its card colour', async () => {
        vi.mocked(ordersApi.articles).mockResolvedValue([
            orderArticle({ color: { bg: '#52525b', fg: '#ffffff' } }),
            orderArticle({ id: 8, name: 'PRO-6S3P-21700-29AH', cell_code: null, color: null }),
        ]);
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={client}>
                <ArticlePicker taken={new Set()} onPick={vi.fn()} />
            </QueryClientProvider>,
        );

        expect(await screen.findByText('PRO-3S4P-21700-EVE50E')).toBeInTheDocument();
        const dots = screen.getAllByTestId('battery-dot');
        expect(dots).toHaveLength(2);
        expect(dots.filter((dot) => dot.getAttribute('style') === null)).toHaveLength(1);
        expect(dots.find((dot) => dot.getAttribute('style') !== null)).toHaveStyle({
            backgroundColor: '#52525b',
        });
    });
});
