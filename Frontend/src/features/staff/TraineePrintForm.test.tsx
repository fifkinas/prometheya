import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import TraineePrintForm from './TraineePrintForm';
import PrintPanel from './PrintPanel';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        printTraineeLabels: vi.fn(),
        printWorkerLabels: vi.fn(),
        printBatteryLabels: vi.fn(),
        previewLabel: vi.fn(),
        getPrintableBatteries: vi.fn(),
    },
}));

vi.mock('@/features/foreman/api/foremanQueries', () => ({
    useWorkersQuery: () => ({ data: [] }),
}));

function renderWithProviders(node: ReactNode) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<>{node}</>, { wrapper });
}

describe('trainee label printing', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(staffApi.printTraineeLabels).mockResolvedValue({
            status: 'success',
            message: 'Відправлено на принтер для стажера 001!',
        });
        vi.mocked(staffApi.previewLabel).mockResolvedValue({
            blob: new Blob(['png'], { type: 'image/png' }),
            exact: false,
        });
        vi.mocked(staffApi.getPrintableBatteries).mockResolvedValue([]);
    });

    it('prints for the trainee whose button was pressed', async () => {
        const user = userEvent.setup();
        renderWithProviders(<TraineePrintForm />);

        await user.click(screen.getByRole('button', { name: '3' }));
        await user.click(screen.getByRole('button', { name: /Друкувати для стажера/ }));

        await waitFor(() => expect(staffApi.printTraineeLabels).toHaveBeenCalledTimes(1));
        expect(staffApi.printTraineeLabels).toHaveBeenCalledWith(3, 1, 1);
    });

    it('sends a hand-typed number as a number, not as a padded string', async () => {
        // The value is interpolated into the EZPL command stream, which is a
        // line protocol: a string field is a place a newline could live, and a
        // newline there is a new command to the printer. The padding to «021»
        // happens on the server, where the label is built.
        const user = userEvent.setup();
        renderWithProviders(<TraineePrintForm />);

        await user.click(screen.getByRole('button', { name: 'Інший' }));
        const field = screen.getByLabelText(/Номер стажера/);
        await user.clear(field);
        await user.type(field, '21');
        await user.click(screen.getByRole('button', { name: /Друкувати для стажера/ }));

        await waitFor(() => expect(staffApi.printTraineeLabels).toHaveBeenCalledWith(21, 1, 1));
    });

    it('shows what will be on the sticker before it is printed', async () => {
        const user = userEvent.setup();
        renderWithProviders(<TraineePrintForm />);

        expect(screen.getByText('Ст_001')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Інший' }));
        const field = screen.getByLabelText(/Номер стажера/);
        await user.clear(field);
        await user.type(field, '21');

        expect(screen.getByText('Ст_021')).toBeInTheDocument();
    });

    it('passes the amount and the starting number through', async () => {
        const user = userEvent.setup();
        renderWithProviders(<TraineePrintForm />);

        const amount = screen.getByLabelText(/Кількість наліпок/);
        await user.clear(amount);
        await user.type(amount, '5');
        const start = screen.getByLabelText(/Почати з №/);
        await user.clear(start);
        await user.type(start, '7');

        await user.click(screen.getByRole('button', { name: /Друкувати для стажера/ }));

        await waitFor(() => expect(staffApi.printTraineeLabels).toHaveBeenCalledWith(1, 5, 7));
    });

    /**
     * The sticker, drawn, not only spelled.
     *
     * The line above the picture says «Ст_021» and is instant; the picture says
     * where on the roll it lands and which number the first one carries. The
     * second is what a run of forty gets wrong — «Почати з №» is typed once and
     * read off a rack afterwards.
     */
    it('asks for a picture of the first sticker of the run', async () => {
        const user = userEvent.setup();
        renderWithProviders(<TraineePrintForm />);

        const start = screen.getByLabelText(/Почати з №/);
        await user.clear(start);
        await user.type(start, '7');

        await waitFor(() =>
            expect(staffApi.previewLabel).toHaveBeenLastCalledWith({
                kind: 'people',
                traineeNumber: 1,
                role: 'trainee',
                startFrom: 7,
            }),
        );
    });

    it('says how many follow the one on screen', async () => {
        const user = userEvent.setup();
        renderWithProviders(<TraineePrintForm />);

        const amount = screen.getByLabelText(/Кількість наліпок/);
        await user.clear(amount);
        await user.type(amount, '4');
        const start = screen.getByLabelText(/Почати з №/);
        await user.clear(start);
        await user.type(start, '7');

        expect(screen.getByText('Показано першу з 4. Номери 7–10.')).toBeInTheDocument();
    });

    it('closes the dialog it was opened in once the job is queued', async () => {
        const user = userEvent.setup();
        const onPrinted = vi.fn();
        renderWithProviders(<TraineePrintForm onPrinted={onPrinted} />);

        await user.click(screen.getByRole('button', { name: /Друкувати для стажера/ }));

        await waitFor(() => expect(onPrinted).toHaveBeenCalledTimes(1));
    });
});

/**
 * The card is a tab of its own since 21.08.2026, so the right decides whether
 * the tab is in the strip at all -- a tab that opens onto a 403 is worse than
 * no tab.
 */
describe('who sees the trainee card in the print panel', () => {
    it('is hidden without the right, so the panel never offers a 403', () => {
        renderWithProviders(<PrintPanel foremanCode="001" permissions={['print_labels']} />);
        expect(screen.queryByRole('tab', { name: 'Стажери' })).not.toBeInTheDocument();
    });

    it('is shown to whoever holds print_trainee_labels', async () => {
        const user = userEvent.setup();
        renderWithProviders(
            <PrintPanel foremanCode="001" permissions={['print_labels', 'print_trainee_labels']} />,
        );

        await user.click(screen.getByRole('tab', { name: 'Стажери' }));
        expect(screen.getByText('Етикетки для стажерів')).toBeInTheDocument();
    });

    it('is hidden when no permissions were passed at all', () => {
        // The prop is optional so older call sites keep compiling; the default
        // has to be "no rights", never "all rights".
        renderWithProviders(<PrintPanel foremanCode="001" />);
        expect(screen.queryByRole('tab', { name: 'Стажери' })).not.toBeInTheDocument();
    });
});

/**
 * «нужно добавить превью и когда печатаешь людям наклейки» — the owner,
 * 22.08.2026.
 *
 * These two tabs were the last without a picture, and they are the two the
 * plant prints most often. What the preview catches is not typography: it is
 * the wrong person, the wrong role prefix and the wrong starting number, each
 * of which is otherwise discovered on a rack of finished stickers.
 */
describe('the worker tab draws the sticker before it prints it', () => {
    it('asks for nothing until somebody is chosen', async () => {
        // «Л-1»: the tab offers names only to a session that may print for
        // other people, so the sticker preview needs a reach to appear at all.
        renderWithProviders(
            <PrintPanel foremanCode="001" permissions={['print_labels']} printFor="trade" />,
        );

        await waitFor(() => expect(staffApi.previewLabel).not.toHaveBeenCalled());
        expect(screen.getByText('Оберіть працівника, щоб побачити етикетку')).toBeInTheDocument();
    });
});
