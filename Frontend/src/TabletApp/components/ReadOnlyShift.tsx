import { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';

import { AlertTriangle, ClipboardCheck, FileText, Hammer, X } from 'lucide-react';

import { foremanApi } from '@/api/foreman.api';
import { Button, Card, Modal, Spinner, useToast } from '@/components/ui';
import PageHeader from '@/components/layout/PageHeader';
import { foremanKeys } from '@/api/queryKeys';
import { getRoleLabel } from '@/lib/roles';

const formatTime = (h: number, m: number) => {
    if (h > 0 && m > 0) return `${h}г ${m}хв`;
    if (h > 0) return `${h}г`;
    if (m > 0) return `${m}хв`;
    return '0г';
};

export default function ReadOnlyShift() {
    const toast = useToast();
    const { shiftId = '' } = useParams();
    const navigate = useNavigate();

    const [showComplaint, setShowComplaint] = useState(false);
    const [complaintText, setComplaintText] = useState('');

    const { data, isLoading: loading } = useQuery({
        queryKey: foremanKeys.readonlyShift(shiftId),
        queryFn: () => foremanApi.getReadonlyShift(shiftId),
        enabled: shiftId !== '',
        retry: false,
    });

    const complainMutation = useMutation({
        mutationFn: () => foremanApi.complain(shiftId, complaintText),
        onSuccess: () => {
            toast.success('Скаргу надіслано автору в Telegram');
            setShowComplaint(false);
            setComplaintText('');
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося відправити скаргу', 6000),
    });

    const isSubmitting = complainMutation.isPending;

    const handleComplain = () => {
        if (!complaintText.trim()) return;
        complainMutation.mutate();
    };

    const handleClose = () => {
        if (window.history.length > 2) {
            void navigate(-1);
        } else {
            window.close();
            void navigate('/');
        }
    };

    if (loading) {
        return (
            <div className="min-h-screen bg-canvas flex flex-col justify-center items-center">
                <Spinner size="lg" className="mb-5" label="Завантаження звіту" />
                <div className="text-ink-muted font-semibold text-lg">
                    Завантаження звіту...
                </div>
            </div>
        );
    }

    if (!data) {
        return (
            <div className="min-h-screen bg-canvas flex flex-col justify-center items-center p-5">
                <h1 className="text-4xl font-semibold text-danger mb-8">Звіт не знайдено</h1>
                <button
                    onClick={handleClose}
                    className="px-10 py-4 bg-surface-hover text-ink rounded-lg font-semibold active:scale-95 transition-transform"
                >
                    Повернутися
                </button>
            </div>
        );
    }

    const dateObj = data.submitted_at ? new Date(data.submitted_at) : null;
    const timeString = dateObj
        ? dateObj.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })
        : 'Невідомо';

    return (
        <div className="min-h-screen bg-canvas p-5 w-full flex justify-center font-sans">
            <div className="w-full max-w-[600px] flex flex-col animate-fade-in">
                {/* COMPLAINT DIALOG -- a bottom sheet: a worker reads the report on
                    a phone one-handed, and the top of the screen is out of thumb
                    reach. */}
                <Modal
                    isOpen={showComplaint}
                    onClose={() => setShowComplaint(false)}
                    placement="bottom"
                    chrome={false}
                    size="sm"
                    className="max-w-[400px]"
                    dismissible={!isSubmitting}
                >
                    <div className="rounded-lg border border-danger/30 bg-surface/95 p-6 shadow-2xl backdrop-blur-xl">
                        <h2 className="mb-2 flex items-center justify-center gap-2 text-xl font-semibold text-danger">
                            <AlertTriangle size={16} aria-hidden="true" />
                            Подати скаргу
                        </h2>
                        <label
                            htmlFor="complaint-text"
                            className="mb-6 block text-center text-sm text-ink-muted"
                        >
                            Опишіть причину розбіжностей у звіті:
                        </label>

                        <textarea
                            id="complaint-text"
                            className="mb-5 h-[120px] resize-none text-ink w-full rounded-md border border-line bg-surface-raised p-3 text-base"
                            placeholder="Наприклад: Артем вказав 8 годин замість 9..."
                            value={complaintText}
                            onChange={(e) => setComplaintText(e.target.value)}
                            disabled={isSubmitting}
                            autoFocus
                        />

                        <div className="flex flex-col gap-3">
                            <Button
                                variant="danger"
                                size="lg"
                                onClick={handleComplain}
                                disabled={isSubmitting || !complaintText.trim()}
                                isLoading={isSubmitting}
                            >
                                Відправити скаргу
                            </Button>
                            <Button
                                variant="secondary"
                                size="lg"
                                onClick={() => setShowComplaint(false)}
                                disabled={isSubmitting}
                            >
                                Скасувати
                            </Button>
                        </div>
                    </div>
                </Modal>

                {/* HEADER */}
                <PageHeader
                    title={`Звіт № ${shiftId}`}
                    actions={
                        <Button
                            variant="ghost"
                            size="icon"
                            aria-label="Закрити"
                            onClick={handleClose}
                        >
                            <X size={20} aria-hidden="true" />
                        </Button>
                    }
                />

                {/* AUTHOR INFO */}
                <Card padding="md" className="mb-8 flex items-center justify-between gap-4">
                    <div className="flex flex-col gap-1">
                        <span className="overline flex items-center gap-1.5">
                            <FileText size={16} aria-hidden="true" />
                            Автор звіту
                        </span>
                        <span className="text-lg text-ink font-semibold">
                            {data.foreman_name} о {timeString}
                        </span>
                    </div>
                    <button
                        onClick={() => setShowComplaint(true)}
                        title="Поскаржитись на звіт"
                        aria-label="Поскаржитись на звіт"
                        className="bg-danger/15 text-danger border border-danger/30 w-12 h-12 rounded-lg flex justify-center items-center cursor-pointer transition-[background-color,color,transform] duration-100 hover:bg-danger/15 active:scale-90 shrink-0"
                    >
                        <AlertTriangle size={16} aria-hidden="true" />
                    </button>
                </Card>

                {/* ATTENDANCE */}
                <div className="w-full mb-8">
                    <h2 className="overline flex items-center gap-2 border-b border-surface-hover pb-3">
                        <ClipboardCheck size={16} aria-hidden="true" />
                        Явка
                    </h2>
                    <div className="flex flex-col gap-3 mt-4">
                        {data.attendances.map((a) => (
                            <div
                                key={a.id}
                                className={`flex justify-between items-center bg-surface p-4 sm:px-6 rounded-md border-l-4 ${a.is_present ? 'border-success' : 'border-danger'}`}
                            >
                                <div className="flex flex-col">
                                    <span className="text-base text-ink font-semibold tracking-tight">
                                        {a.worker_name}
                                    </span>
                                    <span className="text-ink-subtle text-sm mt-0.5 font-medium">
                                        {getRoleLabel(a.role)}
                                    </span>
                                </div>
                                <span
                                    className={`text-xl font-semibold ${a.is_present ? (a.hours >= 9 ? 'text-success' : 'text-accent-text') : 'text-danger'}`}
                                >
                                    {a.is_present ? formatTime(a.hours, a.minutes) : 'Відсутній'}
                                </span>
                            </div>
                        ))}
                    </div>
                </div>

                {/* OUTPUT */}
                <div className="w-full pb-10">
                    <h2 className="overline flex items-center gap-2 border-b border-surface-hover pb-3">
                        <Hammer size={16} aria-hidden="true" />
                        Виробіток
                    </h2>
                    <div className="flex flex-col gap-3 mt-4">
                        {data.work_logs.length === 0 ? (
                            <p className="text-ink-subtle text-center text-sm font-medium py-5">
                                Немає записів про роботу.
                            </p>
                        ) : (
                            data.work_logs.map((wl) => (
                                <div
                                    key={wl.id}
                                    className="flex justify-between items-center bg-surface p-4 sm:px-6 rounded-lg border-l-4 border-accent"
                                >
                                    <div className="flex flex-col">
                                        <span className="text-base text-ink font-semibold tracking-tight">
                                            {wl.worker_name}
                                        </span>
                                        {/* This was `wl.order_number` -- a field the backend never returns
                                        under that name, so "Замовлення: undefined" sat here for months.
                                        The foreman panel does not use orders at all and keeps its
                                        records by battery. */}
                                        <span className="text-ink-muted text-sm mt-1 font-medium">
                                            Батарея: {wl.battery_name}
                                        </span>
                                    </div>
                                    <div className="text-right flex flex-col items-end">
                                        <div className="text-xl font-semibold text-accent-text leading-none">
                                            {wl.amount} <span className="text-sm">шт.</span>
                                        </div>
                                        <div className="overline mt-1.5">
                                            {wl.task_type}
                                        </div>
                                    </div>
                                </div>
                            ))
                        )}
                    </div>
                </div>
            </div>
        </div>
    );
}
