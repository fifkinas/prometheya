import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useForemanStore, type ShiftModalConfig } from '@/store/useForemanStore';
import type { AttendanceRecord } from '@/TabletApp/components/tabs/AttendanceTab';
import type { WorkerInfo } from '@/types';
import { foremanApi, type TraineePromotion } from '@/api/foreman.api';
import type { OfflineReportRow } from '@/features/foreman/useOfflineShiftReplay';
import ForemanDashboard from './ForemanDashboard';

// The dashboard's data plumbing is not under test — only the header's
// permission-gated Control Panel button and the action bar are.
let shiftStatus = 'draft';
// `null` is the server saying nobody handed the shift in; left undefined the
// strip has nothing to say about it either way.
let submittedAt: string | null | undefined = undefined;
// The two the submit lock reads: who is looking at the panel, and whether
// today's roster holds a row for them. `me` is null for an ordinary foreman —
// he is in nobody's list, his own included.
let me: WorkerInfo | null = null;
let attendance: Record<number, AttendanceRecord> = {};
// «ДФ-3» C2: what the server says about a supervisor's book, and the answer
// of its own press. A foreman's book: false, 0, null.
let decidedOnly = false;
let undecidedCount = 0;
let handInSummary: string | null = null;
// «АУ-1»: what the last press or read came to, which the save bar says.
let statusMsg: { text: string; type: string } = { text: '', type: '' };
// The real hook, for the presses whose answer has to travel all the way from
// the server's refusal to the screen.
let realBook = false;
vi.mock('@/TabletApp/components/useForemanDashboard', async (importOriginal) => {
    const { useForemanDashboard: original } =
        await importOriginal<typeof import('@/TabletApp/components/useForemanDashboard')>();
    return {
        useForemanDashboard: (args: Parameters<typeof original>[0]) =>
            realBook
                ? original(args)
                : {
                      state: {
                          shiftStatus,
                          submittedAt,
                          statusMsg,
                          attendance,
                          currentShiftId: 1,
                          decidedOnly,
                          undecidedCount,
                          handInSummary,
                      },
                      actions: {},
                      computed: {
                          me,
                          filteredWorkers: [],
                          availableSpecs: [],
                          tabCounts: { present: 0, absent: 0 },
                      },
                  },
    };
});
// «СК-43»: the offline replay has its own file; here only who it is mounted
// for, and whether its rows reach the top of the book.
const replayAskedWith = vi.fn();
let offlineRows: OfflineReportRow[] = [];
vi.mock('@/features/foreman/useOfflineShiftReplay', () => ({
    useOfflineShiftReplay: (args: { foremanCode: string; enabled: boolean }) => {
        replayAskedWith(args);
        return { rows: offlineRows, retry: vi.fn(), remove: vi.fn() };
    },
}));
// Where a close with no network puts its report («СК-43»).
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());
vi.mock('@/TabletApp/components/tabs/AttendanceTab', () => ({ default: () => null }));
vi.mock('@/TabletApp/components/tabs/WorkLogsTab', () => ({ default: () => null }));
vi.mock('@/TabletApp/components/tabs/DefectsTab', () => ({
    default: ({ onOpenOutput }: { onOpenOutput?: () => void }) => (
        <button type="button" onClick={onOpenOutput}>
            defects-tab
        </button>
    ),
}));
vi.mock('@/TabletApp/components/tabs/ForemanWarehouseTab', () => ({ default: () => null }));
vi.mock('@/features/staff/PrintPanel', () => ({ default: () => null }));
vi.mock('@/features/staff/RegisterWorkerPanel', () => ({ default: () => null }));
// Captured rather than rendered: what the action bar decides to put on screen
// is the thing under test, and the modal itself is covered by its own file.
let lastModal: ShiftModalConfig | null = null;
let confirmClose: () => void = () => {};
vi.mock('@/TabletApp/components/modals/ConfirmModal', () => ({
    default: ({
        modalConfig,
        executeCloseShift,
    }: {
        modalConfig: ShiftModalConfig;
        executeCloseShift: () => void;
    }) => {
        lastModal = modalConfig;
        confirmClose = executeCloseShift;
        return null;
    },
}));
vi.mock('@/TabletApp/components/modals/AbsenceModal', () => ({ default: () => null }));
// The trial questions the tablet would poll for, and what it asked for them
// with: «Р-17» puts the question to «Груп лідер» and «Керівник зміни» only.
let trialQuestions: TraineePromotion[] = [];
const askedForTrials = vi.fn();
vi.mock('@/features/foreman/api/foremanQueries', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/features/foreman/api/foremanQueries')>()),
    useTraineePromotionsQuery: (enabled: boolean) => {
        askedForTrials(enabled);
        return { data: enabled ? trialQuestions : undefined };
    },
}));

const SENIOR: WorkerInfo = {
    id: 7,
    unique_code: 'F1',
    full_name: 'Ткаченко Олег',
    system_role: 'senior',
    specialization: 'senior_welder',
    is_hidden: false,
};

const MARKED: AttendanceRecord = {
    isPresent: true,
    hours: 8,
    minutes: 0,
    absence_reason: null,
    comment: null,
    lockedAt: null,
};

function renderDashboard(
    permissions: string[],
    askedAboutTrials = false,
    embedded = false,
    shiftTab?: { tab: 'ATTENDANCE' | 'WORK_LOGS' | 'DEFECTS'; onTab: (tab: string) => void },
) {
    return render(dashboard(permissions, askedAboutTrials, embedded, shiftTab));
}

let queryClient: QueryClient;

function dashboard(
    permissions: string[],
    askedAboutTrials = false,
    embedded = false,
    shiftTab?: { tab: 'ATTENDANCE' | 'WORK_LOGS' | 'DEFECTS'; onTab: (tab: string) => void },
) {
    // The dashboard now pulls useConfirm/useToast (the reopen flow) and a
    // React Query mutation, so the real providers wrap it — same pattern as
    // useManagementSession.test.tsx.
    return (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>
                        <ForemanDashboard
                            foremanCode="F1"
                            permissions={permissions}
                            askedAboutTrials={askedAboutTrials}
                            {...(embedded ? { embedded: true } : { onLogout: () => {} })}
                            {...shiftTab}
                        />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
}

beforeEach(() => {
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    shiftStatus = 'draft';
    submittedAt = undefined;
    me = null;
    attendance = {};
    decidedOnly = false;
    undecidedCount = 0;
    handInSummary = null;
    statusMsg = { text: '', type: '' };
    realBook = false;
    lastModal = null;
    trialQuestions = [];
    askedForTrials.mockClear();
    replayAskedWith.mockClear();
    offlineRows = [];
    // The hour a closed question stays away is kept for the browser session.
    window.sessionStorage.clear();
    // The modal's state lives in a persisted zustand store, so it outlives the
    // render that opened it and would leak into the next test. The remembered
    // tab is in the same store and outlives it the same way — which is the
    // point of it on a tablet, and a leak here.
    useForemanStore.getState().setModalConfig({ show: false, type: null });
    useForemanStore.getState().setForemanStep('ATTENDANCE');
});

describe('ForemanDashboard', () => {
    it('shows the way to «Панель» to an access_control_panel holder', () => {
        renderDashboard(['access_control_panel']);
        expect(screen.getByRole('button', { name: 'Панель' })).toBeInTheDocument();
    });

    it('hides the way to «Панель» from everyone else', () => {
        renderDashboard([]);
        expect(screen.queryByRole('button', { name: 'Панель' })).not.toBeInTheDocument();
    });

    // «Р-27», pass 3: inside «Панель» as «Зміна» the panel's bar is the
    // header; the tabs of the foreman's day stay.
    it('draws no header of its own when embedded, and keeps its tabs', () => {
        renderDashboard(['access_control_panel', 'submit_reports'], false, true);
        expect(screen.queryByRole('heading', { name: 'Панель бригадира' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Панель' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Мій профіль' })).not.toBeInTheDocument();
        expect(screen.getAllByRole('tab').length).toBeGreaterThan(0);
    });

    // «Р-27d» 3d-2: «Брак» is the third tab of «Зміна», with the shift's own
    // chrome above it and no strip of its own.
    it('draws «Брак» with the shift’s bar and save button, and no strip', () => {
        const onTab = vi.fn();
        renderDashboard(['submit_reports'], false, true, { tab: 'DEFECTS', onTab });
        expect(screen.queryAllByRole('tab')).toHaveLength(0);
        expect(screen.getByRole('button', { name: /Зберегти зміну/ })).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'defects-tab' }));
        expect(onTab).toHaveBeenCalledWith('WORK_LOGS');
    });

    it('draws no «Брак» for a visitor without the right that opens the shift', () => {
        renderDashboard(['print_labels'], false, true, { tab: 'DEFECTS', onTab: vi.fn() });
        expect(screen.queryByRole('button', { name: 'defects-tab' })).not.toBeInTheDocument();
    });

    it('has nothing to recall while the shift is a draft', () => {
        renderDashboard(['submit_reports']);
        expect(screen.queryByRole('button', { name: /Відкликати/ })).not.toBeInTheDocument();
    });

    // «ДФ-1» (owner, 02.10.2026): the shift his own «Моя явка сьогодні» closed.
    // Nothing was handed in, so this is not a recall: it lets a crew in, and
    // the confirmation says what the draft will hold and what it costs to leave it.
    it('opens a self-marked shift for the crew behind a confirmation that says so', async () => {
        shiftStatus = 'closed';
        submittedAt = null;
        renderDashboard(['submit_reports']);

        fireEvent.click(screen.getByRole('button', { name: 'Відкрити зміну для бригади' }));

        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Відкрити зміну для бригади?');
        expect(dialog).toHaveTextContent(/усіма вашими людьми за замовчуванням \(9 год\)/);
        expect(dialog).toHaveTextContent(/інакше ваша відмітка не потрапить у зведення/);
        expect(screen.getByRole('button', { name: 'Відкрити' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Відкликати' })).not.toBeInTheDocument();
    });

    it('lets the foreman recall his own exported shift', () => {
        // Owner decision: the only way back out of `exported` that is not an
        // UPDATE typed into the database by hand.
        shiftStatus = 'exported';
        renderDashboard(['submit_reports']);

        expect(screen.getByRole('button', { name: /Відкликати звіт/ })).toBeInTheDocument();
        expect(screen.getByRole('status')).toHaveTextContent('Зміна: вивантажена');
    });

    it('does not offer to re-close an exported shift', () => {
        // The server refuses it («повторне закриття неможливе»), so the button
        // could only ever produce an error toast — «Відкликати звіт» is the way
        // out, and it sits right next to this one.
        shiftStatus = 'exported';
        renderDashboard(['submit_reports']);

        expect(screen.getByRole('button', { name: /Перезаписати зміну/ })).toBeDisabled();
    });
});

describe('the submit lock on the tablet holder’s own day', () => {
    it('refuses the submit while the holder has no attendance row of their own', () => {
        me = SENIOR;
        renderDashboard(['submit_reports']);

        fireEvent.click(screen.getByRole('button', { name: /Зберегти зміну/ }));

        expect(lastModal).toEqual({ show: true, type: 'self-unmarked' });
    });

    it('asks the ordinary question once that day has an answer', () => {
        me = SENIOR;
        attendance = { [SENIOR.id]: MARKED };
        renderDashboard(['submit_reports']);

        fireEvent.click(screen.getByRole('button', { name: /Зберегти зміну/ }));

        expect(lastModal).toEqual({ show: true, type: 'initial' });
    });

    it('leaves an ordinary foreman alone — he is in no roster, his own included', () => {
        // `me` stays null: «Може відмічати себе» is off for every foreman in
        // the plant today, and his presence is written by the submit itself.
        renderDashboard(['submit_reports']);

        fireEvent.click(screen.getByRole('button', { name: /Зберегти зміну/ }));

        expect(lastModal).toEqual({ show: true, type: 'initial' });
    });
});

/**
 * «Л-3»: the strip is docked under the thumb below `md`, four tabs share the
 * width of a phone, and a tab the person may not open takes a quarter of it
 * to answer 403.
 */
describe('the tabs this session may actually open', () => {
    // The accessible name, not `textContent`: the visible word of «Виробіток»
    // carries a soft hyphen and is hidden from the reader, who gets the plain
    // word beside it («В-27»).
    const tabNames = () =>
        screen.getAllByRole('tab').map((tab) => tab.querySelector('.sr-only')?.textContent);

    it('leaves out the tab whose right the foreman does not hold', () => {
        renderDashboard(['submit_reports', 'print_labels']);

        expect(tabNames()).toEqual(['Явка', 'Виробіток', 'Друк', 'Склад']);
    });

    it('adds «Штат» to whoever registers people', () => {
        renderDashboard(['submit_reports', 'print_labels', 'register_workers']);

        expect(tabNames()).toEqual(['Явка', 'Виробіток', 'Друк', 'Штат', 'Склад']);
    });

    it('puts «Склад» last, behind the right that opens the shift («Ж-4b»)', () => {
        // Last so no tab moves under a thumb that knows where it is; behind
        // submit_reports because that is the door of all five routes.
        renderDashboard([
            'submit_reports',
            'print_labels',
            'register_workers',
            'manage_production',
        ]);

        expect(tabNames()).toEqual(['Явка', 'Виробіток', 'Друк', 'Штат', 'Столи', 'Склад']);
    });

    it('breaks «Виробіток» at a soft hyphen and reads it as one word («В-27»)', () => {
        // The owner's «a», 23.10.2026: six tabs at 360px, every one whole —
        // the long word takes two lines instead of ending in an ellipsis.
        renderDashboard([
            'submit_reports',
            'print_labels',
            'register_workers',
            'manage_production',
        ]);

        const tab = screen.getByRole('tab', { name: 'Виробіток' });
        const shown = tab.querySelector('[aria-hidden="true"]:not(svg)');
        expect(shown?.textContent).toBe('Виробі\u00ADток');
        expect(shown).toHaveClass('whitespace-normal');
        expect(tab.querySelector('.sr-only')?.textContent).toBe('Виробіток');
    });

    it('leaves no tab of the six to an ellipsis («В-27»)', () => {
        renderDashboard([
            'submit_reports',
            'print_labels',
            'register_workers',
            'manage_production',
        ]);

        const tabs = screen.getAllByRole('tab');
        expect(tabs).toHaveLength(6);
        for (const tab of tabs) {
            expect(tab.querySelector('.truncate, .text-ellipsis')).toBeNull();
            expect(tab).not.toHaveClass('truncate');
        }
    });

    it('falls back when the tablet remembers a tab this person may not open', () => {
        // The tablet keeps the last foreman's place. A senior opening it holds
        // fewer rights, and must land somewhere rather than on an empty panel.
        useForemanStore.getState().setForemanStep('STAFF');

        renderDashboard(['submit_reports']);

        expect(screen.getByRole('tab', { name: 'Явка' })).toHaveAttribute('aria-selected', 'true');
        // And the foreman's own place is still waiting for him: the fallback
        // is for this render only and never writes the store back.
        expect(useForemanStore.getState().foremanStep).toBe('STAFF');
    });

    it('is one tablist, moved by CSS and not copied', () => {
        // Two copies — one docked, one in the flow — would be read by a screen
        // reader as eight sections, and both would claim the same ids.
        renderDashboard(['submit_reports', 'print_labels', 'register_workers']);

        expect(screen.getAllByRole('tablist')).toHaveLength(1);
    });

    it('draws no shift chrome for a visitor who only prints', () => {
        // `ForemanDashboardDirect` admits `print_labels` alone, and every
        // shift route refuses it.
        renderDashboard(['print_labels']);

        expect(screen.queryByRole('button', { name: /Зберегти зміну/ })).not.toBeInTheDocument();
        expect(screen.queryByText(/^Зміна:/)).not.toBeInTheDocument();
        expect(tabNames()).toEqual(['Друк']);
    });

    it('renders harmlessly for a session that holds nothing at all', () => {
        // The frame between the redirect deciding and the navigation landing.
        renderDashboard([]);

        expect(screen.getByText('Панель бригадира')).toBeInTheDocument();
        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    });
});

/**
 * «Р-17», owner 20.09.2026:
 * «не старшие, не директор и не программист — только груп лидер и керівник зміни».
 * The tablet asks for the questions only
 * when check-session says this person is asked, and the dialog closes with a
 * cross that brings it back an hour later.
 */
describe('ForemanDashboard and the trial question', () => {
    const QUESTION: TraineePromotion = {
        id: 11,
        worker_id: 42,
        worker_name: 'Коваль Петро',
        spec_code: 'trial_solderer',
        spec_label: 'Стажер паяльщик',
        qualifying_days: 5,
        ended_on: '2026-09-20',
        choices: [{ code: 'solderer', label: 'Паяльщик' }],
    };

    it('does not even ask for the questions on a tablet they are not put to', () => {
        trialQuestions = [QUESTION];
        renderDashboard(['submit_reports']);

        expect(askedForTrials).toHaveBeenLastCalledWith(false);
        expect(screen.queryByText('Стажування закінчилось')).not.toBeInTheDocument();
    });

    it('puts the question to the lead, closable for an hour', () => {
        trialQuestions = [QUESTION];
        renderDashboard(['submit_reports'], true);

        expect(askedForTrials).toHaveBeenLastCalledWith(true);
        expect(screen.getByText('Стажування закінчилось')).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Пізніше, через годину' }));

        expect(screen.queryByText('Стажування закінчилось')).not.toBeInTheDocument();
    });
});

describe('the offline reports this device holds («СК-43»)', () => {
    it('mounts the replay for this foreman, behind the right to submit', () => {
        renderDashboard(['submit_reports']);
        expect(replayAskedWith).toHaveBeenLastCalledWith({ foremanCode: 'F1', enabled: true });
    });

    it('mounts it switched off for a visitor who only prints', () => {
        renderDashboard(['print_labels']);
        expect(replayAskedWith).toHaveBeenLastCalledWith({ foremanCode: 'F1', enabled: false });
    });

    it('says a waiting report at the top of the book', () => {
        offlineRows = [
            {
                key: '0:x',
                payload: {
                    shift_date: '2026-11-11',
                    foreman_code: 'F1',
                    attendances: [],
                    work_logs: [],
                },
                owner: 'own',
                state: 'waiting',
                message: null,
            },
        ];
        renderDashboard(['submit_reports']);
        expect(
            screen.getByText(/Звіт за 11\.11 збережено на цьому пристрої й ще не надіслано/),
        ).toBeInTheDocument();
    });
});

// «ДФ-3» C2 (P-154): a supervisor's press hands in only the people he marked —
// said above the button before it, and with numbers after it.
describe('a book that hands in only decided rows', () => {
    const LINE = /У звіт підуть лише люди, яких ви відмітили\. Ще 108 ви не чіпали/;

    it('says above the button how many untouched people stay out', () => {
        decidedOnly = true;
        undecidedCount = 108;
        renderDashboard(['submit_reports']);
        expect(screen.getByText(LINE)).toBeInTheDocument();
        expect(screen.getByText(/щоб здати людину самому, відмітьте її\./)).toBeInTheDocument();
    });

    it('says nothing when every person in the book was decided', () => {
        decidedOnly = true;
        undecidedCount = 0;
        renderDashboard(['submit_reports']);
        expect(screen.queryByText(/У звіт підуть лише люди/)).not.toBeInTheDocument();
    });

    it('says nothing on a book already handed in', () => {
        decidedOnly = true;
        undecidedCount = 108;
        shiftStatus = 'closed';
        submittedAt = '2026-11-17T09:00:00+02:00';
        renderDashboard(['submit_reports']);
        expect(screen.queryByText(/У звіт підуть лише люди/)).not.toBeInTheDocument();
    });

    it('keeps the press’s answer in the bar while the shift stays handed in', () => {
        decidedOnly = true;
        shiftStatus = 'closed';
        submittedAt = '2026-11-17T09:00:00+02:00';
        handInSummary = 'Зміну здано: відміток — 2. Типових рядків, які не пішли у звіт, — 108.';
        renderDashboard(['submit_reports']);
        expect(
            screen.getByText(
                'Зміну здано: відміток — 2. Типових рядків, які не пішли у звіт, — 108.',
            ),
        ).toBeInTheDocument();
    });

    it('leaves a foreman’s bar exactly as it was', () => {
        // A foreman's book: the server sends neither key, whatever the rows.
        undecidedCount = 0;
        renderDashboard(['submit_reports']);
        expect(screen.queryByText(/У звіт підуть лише люди/)).not.toBeInTheDocument();
        expect(screen.queryByText(/Зміну здано: відміток/)).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Зберегти зміну/ })).toBeInTheDocument();
    });
});

// «АУ-1»: until 24.12.2026 the hook wrote these sentences and no screen drew
// them, so a refused «Зберегти зміну» ended the evening in silence.
describe('what the last press came to, said in the save bar («АУ-1»)', () => {
    const QUEUED = 'Немає мережі: звіт збережено на цьому пристрої';

    /** The book on its real hook; the server answers the reads it needs. */
    function openRealBook() {
        realBook = true;
        vi.spyOn(foremanApi, 'getWorkers').mockResolvedValue([]);
        vi.spyOn(foremanApi, 'getShiftDay').mockRejectedValue(new Error('not asked here'));
        vi.spyOn(foremanApi, 'getCurrentShift').mockResolvedValue({
            shift_id: 42,
            shift_status: 'draft',
            attendances: [],
            others_comments: [],
        } as unknown as Awaited<ReturnType<typeof foremanApi.getCurrentShift>>);
    }

    async function closeTheShift() {
        await act(async () => {
            confirmClose();
            await Promise.resolve();
        });
    }

    const waitingReport = (state: 'waiting' | 'refused'): OfflineReportRow => ({
        key: '0:x',
        payload: {
            shift_date: '2026-12-24',
            foreman_code: 'F1',
            attendances: [],
            work_logs: [],
        },
        owner: 'own',
        state,
        message: state === 'refused' ? 'Зміну вже здано' : null,
    });

    it('says the server’s refusal of a close in the server’s own words', async () => {
        openRealBook();
        const detail = 'Цей табель уже вивантажено - зверніться до керівника зміни';
        vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(new ApiError(409, { detail }));
        renderDashboard(['submit_reports']);
        await waitFor(() => expect(foremanApi.getCurrentShift).toHaveBeenCalled());

        await closeTheShift();

        expect(await screen.findByText(detail)).toHaveAttribute('role', 'alert');
        expect(screen.getByRole('button', { name: /Зберегти зміну/ })).toBeInTheDocument();
    });

    it('says that the shift did not load', async () => {
        openRealBook();
        vi.spyOn(foremanApi, 'getCurrentShift').mockRejectedValue(
            new ApiError(502, { detail: 'Bad Gateway' }),
        );
        renderDashboard(['submit_reports']);

        expect(
            await screen.findByText('Зміну не завантажено: сервер не відповів. Оновіть сторінку.'),
        ).toHaveAttribute('role', 'alert');
    });

    it('says why, in the server’s words, when it was the server that refused the shift', async () => {
        openRealBook();
        const detail = 'Немає права здавати зміну';
        vi.spyOn(foremanApi, 'getCurrentShift').mockRejectedValue(new ApiError(403, { detail }));
        renderDashboard(['submit_reports']);

        expect(await screen.findByText(`Зміну не завантажено. ${detail}`)).toHaveAttribute(
            'role',
            'alert',
        );
    });

    it('tells a warning by its icon, not by its colour alone', () => {
        statusMsg = { text: QUEUED, type: 'warning' };
        const { unmount } = renderDashboard(['submit_reports']);
        expect(screen.getByText(QUEUED).querySelector('svg')).not.toBeNull();
        unmount();

        statusMsg = { text: 'Збереження…', type: '' };
        renderDashboard(['submit_reports']);
        expect(screen.getByText('Збереження…').querySelector('svg')).toBeNull();
    });

    it('keeps the queued line only while the report is waiting on the device', async () => {
        openRealBook();
        offlineRows = [waitingReport('waiting')];
        vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(new TypeError('Failed to fetch'));
        const { rerender } = renderDashboard(['submit_reports']);
        await waitFor(() => expect(foremanApi.getCurrentShift).toHaveBeenCalled());

        await closeTheShift();

        expect(await screen.findByText(QUEUED)).toHaveAttribute('role', 'status');
        // Delivered: the notice at the top is gone, and «немає мережі» with it.
        offlineRows = [];
        rerender(dashboard(['submit_reports']));
        expect(screen.queryByText(QUEUED)).not.toBeInTheDocument();
        // Refused: the notice says so, and this line would say the opposite.
        offlineRows = [waitingReport('refused')];
        rerender(dashboard(['submit_reports']));
        expect(screen.queryByText(QUEUED)).not.toBeInTheDocument();
    });

    it('calls an error out and says the rest quietly', () => {
        statusMsg = { text: 'Сервер не відповів. Спробуйте здати звіт ще раз.', type: 'error' };
        const { unmount } = renderDashboard(['submit_reports']);
        expect(screen.getByRole('alert')).toHaveTextContent('Сервер не відповів');
        unmount();

        statusMsg = { text: 'Успішно збережено!', type: 'success' };
        renderDashboard(['submit_reports']);
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(screen.getByText('Успішно збережено!')).toHaveAttribute('role', 'status');
    });

    it('stands in the same bar as the button, and is never cut with «…»', () => {
        statusMsg = { text: 'Сервер не відповів. Спробуйте здати звіт ще раз.', type: 'error' };
        renderDashboard(['submit_reports']);
        const line = screen.getByRole('alert');
        expect(line.parentElement).toContainElement(
            screen.getByRole('button', { name: /Зберегти зміну/ }),
        );
        expect(line.className).not.toMatch(/truncate|ellipsis|line-clamp|whitespace-nowrap/);
    });

    it('says a supervisor’s two numbers once, not twice', () => {
        decidedOnly = true;
        shiftStatus = 'closed';
        submittedAt = '2026-12-24T17:00:00+02:00';
        handInSummary = 'Зміну здано: відміток - 2. Типових рядків, які не пішли у звіт, - 108.';
        statusMsg = { text: handInSummary, type: 'success' };
        renderDashboard(['submit_reports']);
        expect(screen.getAllByText(handInSummary)).toHaveLength(1);
    });

    it('draws no line while there is nothing to say', () => {
        renderDashboard(['submit_reports']);
        const bar = screen.getByRole('button', { name: /Зберегти зміну/ }).parentElement;
        expect(bar?.parentElement?.querySelector('p')).toBeNull();
    });
});
