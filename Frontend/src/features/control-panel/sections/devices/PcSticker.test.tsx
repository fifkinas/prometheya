/**
 * «Надрукувати наклейку на ПК» («ПГ-4», P-168 D5).
 *
 * What is pinned: the button opens a panel under the row, on the PC's own
 * printer when it has one; the picture is the server's PNG for the chosen
 * machine; another machine asks for its own picture; a roll too narrow says
 * the server's sentence where the picture would be and «Надрукувати» stays
 * off; a print closes the panel and names what was sent; a refused print says
 * the server's sentence and the panel stays; without printers there is no
 * button.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { devicesApi, type StationPc } from '@/api/devices.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { stationPc } from '@/test/stationPcs';

import PcGroup from './PcGroup';
import { usePcActions } from './usePcActions';

vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return {
        ...actual,
        devicesApi: {
            wakePc: vi.fn(),
            renamePc: vi.fn(),
            getPcSticker: vi.fn(),
            printPcSticker: vi.fn(),
        },
    };
});

const WORD = 'Надрукувати наклейку на ПК';
const TEXT = 'ПК столу · station-1';
const TOO_WIDE =
    'Наклейка «ПК столу · station-1» не вміщається в один рядок на рулоні 30 × 20 мм. Оберіть принтер із ширшою наклейкою.';
const PRINTERS = [
    { code: 'spec', label_uk: 'Великі наклейки' },
    { code: 'people', label_uk: 'Працівники' },
    { code: 'st_1', label_uk: 'Принтер столу 1' },
];

function Harness({ pc, printers }: { pc: StationPc; printers: typeof PRINTERS }) {
    const actions = usePcActions();
    return <PcGroup pc={pc} actions={actions} onAttach={vi.fn()} stickerPrinters={printers} />;
}

function renderRow(pc: StationPc, printers = PRINTERS) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const Wrap = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<Harness pc={pc} printers={printers} />, { wrapper: Wrap });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(devicesApi.getPcSticker).mockImplementation((_id, code) =>
        code === 'people'
            ? Promise.reject(new ApiError(422, { detail: TOO_WIDE }))
            : Promise.resolve({ text: TEXT, png: `png-of-${code}` }),
    );
    vi.mocked(devicesApi.printPcSticker).mockResolvedValue({
        text: TEXT,
        printer_label: 'Великі наклейки',
    });
});

describe('«Надрукувати наклейку на ПК»', () => {
    it('opens on the PC’s own printer and shows the server’s picture of it', async () => {
        const user = userEvent.setup();
        // The fixture PC's own card is «st_1», the third machine in the list.
        const own = stationPc().printers[0]?.code;
        expect(own).toBe('st_1');
        renderRow(stationPc());

        await user.click(screen.getByRole('button', { name: WORD }));

        const picture = await screen.findByRole('img', { name: `Наклейка «${TEXT}»` });
        expect(picture).toHaveAttribute('src', `data:image/png;base64,png-of-${own}`);
        expect(devicesApi.getPcSticker).toHaveBeenCalledWith(1, own);
    });

    it('another machine asks for its own picture; a narrow roll says why and blocks the press', async () => {
        const user = userEvent.setup();
        renderRow(stationPc({ printers: [] }));
        await user.click(screen.getByRole('button', { name: WORD }));
        expect(await screen.findByRole('img')).toHaveAttribute(
            'src',
            'data:image/png;base64,png-of-spec',
        );

        await user.selectOptions(screen.getByLabelText('Принтер'), 'people');

        expect(await screen.findByText(TOO_WIDE)).toBeInTheDocument();
        expect(screen.queryByRole('img')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Надрукувати' })).toBeDisabled();
    });

    it('a print closes the panel and names what was sent and where', async () => {
        const user = userEvent.setup();
        renderRow(stationPc({ printers: [] }));
        await user.click(screen.getByRole('button', { name: WORD }));
        await screen.findByRole('img');

        await user.click(screen.getByRole('button', { name: 'Надрукувати' }));

        expect(devicesApi.printPcSticker).toHaveBeenCalledWith(1, 'spec');
        expect(
            await screen.findByText(`Наклейку «${TEXT}» відправлено на «Великі наклейки»`),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Надрукувати' })).not.toBeInTheDocument();
    });

    it('a refused print says the server’s sentence and the panel stays', async () => {
        vi.mocked(devicesApi.printPcSticker).mockRejectedValue(
            new ApiError(503, { detail: 'Принтер «Великі наклейки» не відповідає' }),
        );
        const user = userEvent.setup();
        renderRow(stationPc({ printers: [] }));
        await user.click(screen.getByRole('button', { name: WORD }));
        await screen.findByRole('img');

        await user.click(screen.getByRole('button', { name: 'Надрукувати' }));

        expect(
            await screen.findByText('Принтер «Великі наклейки» не відповідає'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Надрукувати' })).toBeEnabled();
    });

    it('without a printer on the page there is no button', () => {
        renderRow(stationPc(), []);
        expect(screen.queryByRole('button', { name: WORD })).not.toBeInTheDocument();
    });
});
