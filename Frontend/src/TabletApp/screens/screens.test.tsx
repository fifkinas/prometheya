/**
 * Render tests for the kiosk screens (A-1 remainder / F-6).
 *
 * The state machine behind them is covered by useTabletCore.test.ts; these
 * pin what a worker actually sees at each step and that every screen stays
 * accessible — the kiosk is used with gloves, across an aisle, and its
 * status changes must be announced, not only shown.
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import type { useTabletCore } from '@/TabletApp/useTabletCore';
import QrScreen from './QrScreen';
import RoleSelectScreen from './RoleSelectScreen';
import PrintOptionsScreen from './PrintOptionsScreen';
import PrintStatusScreen from './PrintStatusScreen';
import BatteryPrintScreen from './BatteryPrintScreen';
import { expectNoA11yViolations } from '@/test/a11y';

type TabletCore = ReturnType<typeof useTabletCore>;

const makeState = (over: Partial<TabletCore['state']> = {}): TabletCore['state'] => ({
    viewMode: 'main',
    isConnected: true,
    wsSessionId: 'sess-42',
    currentStep: 'QR_SCAN',
    statusMessage: '',
    workerFullName: '',
    role: null,
    amount: '1',
    startFrom: '1',
    batteryType: '6s3p',
    selectedMonth: '08',
    selectedYear: '2026',
    batteryAmount: '1',
    foremanCode: '',
    ...over,
});

const makeActions = (): TabletCore['actions'] => ({
    setViewMode: vi.fn(),
    setCurrentStep: vi.fn(),
    setRole: vi.fn(),
    setAmount: vi.fn(),
    setStartFrom: vi.fn(),
    setBatteryType: vi.fn(),
    setSelectedMonth: vi.fn(),
    setSelectedYear: vi.fn(),
    setBatteryAmount: vi.fn(),
    setForemanCode: vi.fn(),
    handlePrint: vi.fn(),
    handleBatteryPrint: vi.fn(async () => {}),
    handleNumberInput: vi.fn(),
    resetToStart: vi.fn(),
});

describe('QrScreen', () => {
    it('shows a named QR image and the scan prompt when connected', () => {
        render(<QrScreen isConnected={true} wsSessionId="sess-42" />);

        expect(screen.getByText('Відскануйте QR-код з телефона')).toBeInTheDocument();
        // The name matters twice: it is what a screen reader announces, and
        // it is the proof the QR svg is not an anonymous role="img" graphic.
        expect(screen.getByRole('img', { name: 'QR-код для входу' })).toBeInTheDocument();
    });

    it('shows the waiting banner instead of a dead QR when disconnected', () => {
        render(<QrScreen isConnected={false} wsSessionId="loading" />);

        expect(screen.getByText('Очікування сервера…')).toBeInTheDocument();
        expect(screen.queryByText('Відскануйте QR-код з телефона')).not.toBeInTheDocument();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<QrScreen isConnected={true} wsSessionId="sess-42" />);
        await expectNoA11yViolations(container);
    });
});

describe('RoleSelectScreen', () => {
    it('greets the worker by name', () => {
        render(<RoleSelectScreen workerFullName="Іван Коваль" actions={makeActions()} />);
        expect(screen.getByText('Хто ви сьогодні, Іван Коваль?')).toBeInTheDocument();
    });

    it('picking a role advances to the amount step', async () => {
        const actions = makeActions();
        render(<RoleSelectScreen workerFullName="" actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Пайщик' }));

        expect(actions.setRole).toHaveBeenCalledWith('solderer');
        expect(actions.setCurrentStep).toHaveBeenCalledWith('AMOUNT_INPUT');
    });

    it('«Назад до QR» hands the screen back to the next worker', async () => {
        const actions = makeActions();
        render(<RoleSelectScreen workerFullName="" actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Назад до QR' }));
        expect(actions.resetToStart).toHaveBeenCalled();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <RoleSelectScreen workerFullName="Іван Коваль" actions={makeActions()} />,
        );
        await expectNoA11yViolations(container);
    });
});

describe('PrintOptionsScreen', () => {
    it('submitting the form prints', async () => {
        const actions = makeActions();
        render(<PrintOptionsScreen state={makeState({ amount: '3' })} actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Роздрукувати' }));
        expect(actions.handlePrint).toHaveBeenCalled();
    });

    it('both fields are labelled for a screen reader', () => {
        render(<PrintOptionsScreen state={makeState()} actions={makeActions()} />);

        expect(screen.getByLabelText('Кількість наліпок')).toBeInTheDocument();
        expect(screen.getByLabelText('Почати з номера')).toBeInTheDocument();
    });

    it('going back to role selection resets the print form', async () => {
        const actions = makeActions();
        render(<PrintOptionsScreen state={makeState()} actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Назад до вибору ролі' }));

        expect(actions.setCurrentStep).toHaveBeenCalledWith('ROLE_SELECT');
        expect(actions.setRole).toHaveBeenCalledWith(null);
        expect(actions.setStartFrom).toHaveBeenCalledWith('1');
        expect(actions.setAmount).toHaveBeenCalledWith('1');
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <PrintOptionsScreen state={makeState()} actions={makeActions()} />,
        );
        await expectNoA11yViolations(container);
    });
});

describe('PrintStatusScreen', () => {
    it('the printing state is announced politely, with a fallback message', () => {
        render(<PrintStatusScreen step="PRINTING" statusMessage="" />);

        const region = screen.getByText('Друкуємо…');
        // The worker is looking at the printer, not the tablet — the state
        // must be spoken by a screen reader, not only shown.
        expect(region).toHaveAttribute('aria-live', 'polite');
    });

    it('the result interrupts assertively', () => {
        render(<PrintStatusScreen step="RESULT" statusMessage="Готово!" />);
        expect(screen.getByText('Готово!')).toHaveAttribute('aria-live', 'assertive');
    });

    it('an error message is shown verbatim', () => {
        render(<PrintStatusScreen step="RESULT" statusMessage="Помилка: принтер вимкнено" />);
        expect(screen.getByText('Помилка: принтер вимкнено')).toBeInTheDocument();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<PrintStatusScreen step="RESULT" statusMessage="Готово!" />);
        await expectNoA11yViolations(container);
    });
});

describe('BatteryPrintScreen', () => {
    it('marks the chosen battery type for assistive tech', () => {
        render(
            <BatteryPrintScreen
                state={makeState({ batteryType: '3s9p' })}
                actions={makeActions()}
            />,
        );

        expect(screen.getByRole('button', { name: '3S9P' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(screen.getByRole('button', { name: '6S3P' })).toHaveAttribute(
            'aria-pressed',
            'false',
        );
    });

    it('month, year and quantity are labelled controls', () => {
        render(<BatteryPrintScreen state={makeState()} actions={makeActions()} />);

        expect(screen.getByLabelText('Місяць')).toHaveValue('08');
        expect(screen.getByLabelText('Рік')).toHaveValue('2026');
        expect(screen.getByLabelText('Кількість етикеток батарей')).toHaveValue('1');
    });

    it('the print button starts the battery print', async () => {
        const actions = makeActions();
        render(<BatteryPrintScreen state={makeState()} actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Друкувати батареї' }));
        expect(actions.handleBatteryPrint).toHaveBeenCalled();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <BatteryPrintScreen state={makeState()} actions={makeActions()} />,
        );
        await expectNoA11yViolations(container);
    });
});
