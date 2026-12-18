import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useRef, useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { directorApi, type BatteryCell, type BatteryConfig } from '@/api/director.api';
import ArticleBuilder from './ArticleBuilder';
import { emptyArticleDraft, type ArticleDraft } from './articleDraft';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getBatteryTitleFit: vi.fn(),
        createCell: vi.fn(),
        getCellManufacturers: vi.fn(),
    },
}));

const EVE: BatteryCell = {
    id: 3,
    code: 'EVE50E',
    manufacturer_code: 'eve',
    manufacturer: 'EVE',
    model: 'INR21700-50E',
    form_factor: '21700',
    chemistry: 'Li-ion',
    capacity_mah: 5000,
    nominal_voltage_mv: 3600,
    max_discharge_ma: 10000,
    datasheet_url: null,
    is_active: true,
};

const HOUSE = 'PRO-6S3P-21700-EVE50E-01';
const STARLINK = 'PRO-6S3P-21700-EVE50E-01 (стрлк)';

/** The builder with the state its card modal would hold, read back by the test. */
function Harness({
    batteries,
    onDraft,
}: {
    batteries: BatteryConfig[];
    onDraft: (draft: ArticleDraft) => void;
}) {
    const [draft, setDraft] = useState<ArticleDraft>({
        ...emptyArticleDraft(),
        series: '6',
        parallel: '3',
        cellCode: 'EVE50E',
    });
    const fieldRef = useRef<(HTMLInputElement & HTMLSelectElement) | null>(null);
    return (
        <ArticleBuilder
            batteries={batteries}
            cells={[EVE]}
            draft={draft}
            onChange={(next) => {
                setDraft(next);
                onDraft(next);
            }}
            canType
            onCellsChanged={() => {}}
            onOpenExisting={() => {}}
            fieldRef={fieldRef}
        />
    );
}

function renderBuilder(batteries: BatteryConfig[] = []) {
    const seen: { draft: ArticleDraft | null } = { draft: null };
    const onDraft = (draft: ArticleDraft) => {
        seen.draft = draft;
    };
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <Harness batteries={batteries} onDraft={onDraft} />
            </ToastProvider>
        </QueryClientProvider>,
    );
    return seen;
}

const field = () => screen.getByLabelText<HTMLInputElement>('Артикул');

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getBatteryTitleFit).mockImplementation((name: string) =>
        Promise.resolve({
            chars: name.length,
            by_scheme: name === HOUSE,
            problem: null,
            labels: [
                {
                    kind: 'battery_spec',
                    caption: 'Характеристики',
                    lines: name.length > 27 ? 2 : 1,
                    note:
                        name.length > 27
                            ? 'Характеристики 58×40: 2 рядки, рядків характеристик уміщається 7'
                            : 'Характеристики 58×40: 1 рядок, рядків характеристик уміщається 8',
                },
            ],
        }),
    );
});

describe('the article field («Ж-1e»)', () => {
    it('writes itself from the parts and says it is by the scheme', async () => {
        renderBuilder();

        expect(field().value).toBe(HOUSE);
        expect(screen.getByText('За схемою')).toBeInTheDocument();
        expect(screen.getByText('24 / 48')).toBeInTheDocument();
        expect(
            await screen.findByText(
                'Характеристики 58×40: 1 рядок, рядків характеристик уміщається 8',
            ),
        ).toBeInTheDocument();
    });

    it("takes the owner's Starlink name, keeps -01's parts and only notes the scheme", async () => {
        const seen = renderBuilder();

        await userEvent.type(field(), ' (стрлк)');

        expect(field().value).toBe(STARLINK);
        expect(screen.getByText('Не за схемою - дозволено')).toBeInTheDocument();
        expect(screen.getByText('32 / 48')).toBeInTheDocument();
        expect(seen.draft?.series).toBe('6');
        expect(seen.draft?.cellCode).toBe('EVE50E');
        expect(
            await screen.findByText(
                'Характеристики 58×40: 2 рядки, рядків характеристик уміщається 7',
            ),
        ).toBeInTheDocument();
        await waitFor(() =>
            expect(directorApi.getBatteryTitleFit).toHaveBeenLastCalledWith(
                STARLINK,
                { break: null, font: null },
                // A name alone: no card's rows to lay the big sticker out with.
                null,
            ),
        );
    });

    it('puts the name back in step with the parts on «Скласти за схемою»', async () => {
        renderBuilder();
        await userEvent.type(field(), ' (стрлк)');

        await userEvent.click(screen.getByRole('button', { name: 'Скласти за схемою' }));

        expect(field().value).toBe(HOUSE);
        expect(screen.getByText('За схемою')).toBeInTheDocument();
    });

    it('fills the four fields from a typed name spelled by the scheme', async () => {
        const seen = renderBuilder();

        await userEvent.clear(field());
        await userEvent.type(field(), 'PRO-8S2P-21700-EVE50E-03');

        expect(seen.draft).toMatchObject({
            series: '8',
            parallel: '2',
            cellCode: 'EVE50E',
            revision: '3',
        });
        expect(screen.getByText('За схемою')).toBeInTheDocument();
    });

    it('refuses forty-nine characters in the words the server uses', async () => {
        renderBuilder();

        await userEvent.type(field(), ' ДЛЯ ЗАМОВНИКА З ДНІПРА.!');

        expect(screen.getByText('49 / 48')).toBeInTheDocument();
        expect(
            screen.getByText('Артикул - не довше 48 символів, а тут 49. Скоротіть його'),
        ).toBeInTheDocument();
    });

    it('names a card that differs only in case', async () => {
        renderBuilder([{ name: 'PRO-6S3P-21700-EVE50E-01 (СТРЛК)' } as BatteryConfig]);

        await userEvent.type(field(), ' (стрлк)');

        expect(
            screen.getByText(
                'Є картка «PRO-6S3P-21700-EVE50E-01 (СТРЛК)» - назви відрізняються лише великими й малими літерами. Змініть назву або відкрийте наявну',
            ),
        ).toBeInTheDocument();
    });
});
