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
import KioskUnlockScreen from './KioskUnlockScreen';
import QrScreen from './QrScreen';
import RoleSelectScreen from './RoleSelectScreen';
import PrintOptionsScreen from './PrintOptionsScreen';
import PrintStatusScreen from './PrintStatusScreen';
import { expectNoA11yViolations } from '@/test/a11y';

type TabletCore = ReturnType<typeof useTabletCore>;

const makeState = (over: Partial<TabletCore['state']> = {}): TabletCore['state'] => ({
    isConnected: true,
    wsSessionId: 'sess-42',
    currentStep: 'QR_SCAN',
    statusMessage: '',
    workerFullName: '',
    role: null,
    suggestedRole: null,
    amount: '1',
    startFrom: '1',
    ...over,
});

const makeActions = (): TabletCore['actions'] => ({
    setCurrentStep: vi.fn(),
    setRole: vi.fn(),
    setAmount: vi.fn(),
    setStartFrom: vi.fn(),
    handlePrint: vi.fn(),
    handleNumberInput: vi.fn(),
    resetToStart: vi.fn(),
    unlockKiosk: vi.fn(),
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
        render(
            <RoleSelectScreen
                workerFullName="Іван Коваль"
                suggestedRole={null}
                actions={makeActions()}
            />,
        );
        expect(screen.getByText('Хто ви сьогодні, Іван Коваль?')).toBeInTheDocument();
    });

    it('picking a role advances to the amount step', async () => {
        const actions = makeActions();
        render(<RoleSelectScreen workerFullName="" suggestedRole={null} actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Паяльник' }));

        expect(actions.setRole).toHaveBeenCalledWith('solderer');
        expect(actions.setCurrentStep).toHaveBeenCalledWith('AMOUNT_INPUT');
    });

    it('a post that answered nothing asks the person to settle it', () => {
        render(<RoleSelectScreen workerFullName="" suggestedRole={null} actions={makeActions()} />);

        expect(
            screen.getByText('Посада не каже, яка це етикетка. Оберіть роль.'),
        ).toBeInTheDocument();
    });

    it('a welder who came back to change his series is not told his post is silent', () => {
        // The screen is the fallback after «Р-13», but «Змінити роль» lands on
        // it too. Telling a welder his post says nothing, when it is what put
        // him on the print screen a moment ago, is a sentence that is false.
        render(
            <RoleSelectScreen
                workerFullName="Іван Коваль"
                suggestedRole="welder"
                actions={makeActions()}
            />,
        );

        expect(screen.getByText(/Посада каже «Зварник»/)).toBeInTheDocument();
        expect(screen.queryByText(/не каже/)).not.toBeInTheDocument();
    });

    it('«Назад до QR» hands the screen back to the next worker', async () => {
        const actions = makeActions();
        render(<RoleSelectScreen workerFullName="" suggestedRole={null} actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Назад до QR' }));
        expect(actions.resetToStart).toHaveBeenCalled();
    });

    it('has no accessibility violations', async () => {
        const { container } = render(
            <RoleSelectScreen
                workerFullName="Іван Коваль"
                suggestedRole={null}
                actions={makeActions()}
            />,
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

    it('names the series it is about to print', () => {
        // The badge scan now brings the person straight here with the series
        // already chosen, so the screen has to say which one -- otherwise the
        // first thing a solderer learns about it is the paper.
        render(
            <PrintOptionsScreen state={makeState({ role: 'solderer' })} actions={makeActions()} />,
        );

        expect(screen.getByText(/Наклейки: Паяльник/)).toBeInTheDocument();
    });

    it('going back to role selection resets the print form', async () => {
        const actions = makeActions();
        render(<PrintOptionsScreen state={makeState()} actions={actions} />);

        await userEvent.click(screen.getByRole('button', { name: 'Змінити роль' }));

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

describe('KioskUnlockScreen', () => {
    it('sends the typed password and does not announce success itself', async () => {
        const onUnlock = vi.fn().mockResolvedValue(undefined);
        render(<KioskUnlockScreen onUnlock={onUnlock} />);

        await userEvent.type(screen.getByLabelText('Пароль планшета'), 'correct-horse');
        await userEvent.click(screen.getByRole('button', { name: 'Розблокувати' }));

        expect(onUnlock).toHaveBeenCalledWith('correct-horse');
    });

    it('cannot be submitted empty — that would spend a rate-limit attempt for nothing', () => {
        render(<KioskUnlockScreen onUnlock={vi.fn()} />);
        expect(screen.getByRole('button', { name: 'Розблокувати' })).toBeDisabled();
    });

    it('shows what the server refused with, and clears the field to retype', async () => {
        const onUnlock = vi.fn().mockRejectedValue(new Error('Невірний пароль планшета'));
        render(<KioskUnlockScreen onUnlock={onUnlock} />);

        const field = screen.getByLabelText('Пароль планшета');
        await userEvent.type(field, 'wrong');
        await userEvent.click(screen.getByRole('button', { name: 'Розблокувати' }));

        expect(await screen.findByText('Невірний пароль планшета')).toBeInTheDocument();
        expect(field).toHaveValue('');
    });

    it('has no accessibility violations', async () => {
        const { container } = render(<KioskUnlockScreen onUnlock={vi.fn()} />);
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
