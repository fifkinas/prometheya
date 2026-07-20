import React from 'react';
import { createPortal } from 'react-dom';
import type { PrintStep } from '@/MobileAuth/hooks/useMobilePrint';

interface PrintModalProps {
    printStep: PrintStep;
    setPrintStep: React.Dispatch<React.SetStateAction<PrintStep>>;
    setPrintRole: React.Dispatch<React.SetStateAction<'welder' | 'solderer' | 'handyman' | null>>;
    printAmount: string;
    setPrintAmount: React.Dispatch<React.SetStateAction<string>>;
    printStartFrom: string;
    setPrintStartFrom: React.Dispatch<React.SetStateAction<string>>;
    printResultMsg: string;
    onPrint: () => void;
    onClose: () => void;
}

export function PrintModal({
                               printStep, setPrintStep, setPrintRole,
                               printAmount, setPrintAmount,
                               printStartFrom, setPrintStartFrom,
                               printResultMsg, onPrint, onClose
                           }: PrintModalProps) {

    const handleNumberInput = (value: string, setter: React.Dispatch<React.SetStateAction<string>>) => {
        const onlyDigits = value.replace(/\D/g, '');
        if (onlyDigits === '') setter('');
        else {
            const num = parseInt(onlyDigits, 10);
            setter(num > 1000 ? '1000' : String(num));
        }
    };

    // 🔥 СТВОРЮЄМО КОНТЕНТ МОДАЛКИ
    // position: fixed + inset: 0 гарантують, що воно розтягнеться рівно на видиму частину екрана
    const modalContent = (
        <div style={{
            position: 'fixed',
            top: 0, left: 0, right: 0, bottom: 0,
            width: '100vw', height: '100vh',
            backgroundColor: 'rgba(0, 0, 0, 0.85)',
            display: 'flex', justifyContent: 'center', alignItems: 'center',
            zIndex: 999999, margin: 0, padding: 0
        }}>
            <div className="print-modal-content">

                {printStep === 'ROLE' && (
                    <>
                        <h2 className="modal-title">Хто ви сьогодні?</h2>
                        <div className="role-grid-mobile">
                            <button className="role-btn solderer" onClick={() => { setPrintRole('solderer'); setPrintStep('AMOUNT'); }}>Пайщик</button>
                            <button className="role-btn welder" onClick={() => { setPrintRole('welder'); setPrintStep('AMOUNT'); }}>Зварщик</button>
                        </div>
                        <button className="cancel-btn" onClick={onClose}>Скасувати</button>
                    </>
                )}

                {printStep === 'AMOUNT' && (
                    <>
                        <h2 className="modal-title">Кількість наліпок:</h2>
                        <div className="amount-wrapper-mobile">
                            <button className="circle-btn" onClick={() => setPrintAmount(a => String(Math.max(1, (parseInt(a) || 1) - 1)))}>-</button>
                            <input
                                type="tel" inputMode="numeric" value={printAmount}
                                onChange={(e) => handleNumberInput(e.target.value, setPrintAmount)}
                                onBlur={() => { if (printAmount === '' || parseInt(printAmount) < 1) setPrintAmount('1'); }}
                                className="amount-input-mobile"
                            />
                            <button className="circle-btn" onClick={() => setPrintAmount(a => String(Math.min(1000, (parseInt(a) || 1) + 1)))}>+</button>
                        </div>

                        <h2 className="modal-title" style={{ marginTop: '20px' }}>Почати з номера:</h2>
                        <input
                            type="tel" inputMode="numeric" value={printStartFrom}
                            onChange={(e) => handleNumberInput(e.target.value, setPrintStartFrom)}
                            onBlur={() => { if (printStartFrom === '' || parseInt(printStartFrom) < 1) setPrintStartFrom('1'); }}
                            className="amount-input-mobile start-from-mobile"
                        />

                        <button className="print-confirm-btn" onClick={onPrint}>НАДРУКУВАТИ</button>
                        <button className="cancel-btn" onClick={() => setPrintStep('ROLE')}>Назад</button>
                    </>
                )}

                {printStep === 'PRINTING' && (
                    <div className="modal-status loading">Відправка на принтер...</div>
                )}

                {printStep === 'RESULT' && (
                    <div className="modal-status success">{printResultMsg}</div>
                )}
            </div>
        </div>
    );

    // 🔥 РЕАКТ ПОРТАЛ: Рендерить модалку фізично в <body>, уникаючи багів CSS
    return createPortal(modalContent, document.body);
}