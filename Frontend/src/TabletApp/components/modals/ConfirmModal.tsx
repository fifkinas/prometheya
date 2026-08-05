import { createPortal } from 'react-dom';

export default function ConfirmModal({ modalConfig, setModalConfig, executeCloseShift }: any) {
    if (!modalConfig.show) return null;

    const isOverwrite = modalConfig.type === 'overwrite';
    const colorClass = isOverwrite ? 'text-red-500' : 'text-blue-500';
    const borderClass = isOverwrite ? 'border-red-500' : 'border-blue-500';
    const bgClass = isOverwrite ? 'bg-red-500' : 'bg-blue-500';
    const shadowClass = isOverwrite ? 'shadow-red-500/20' : 'shadow-blue-500/20';

    const modalContent = (
        <div className="fixed inset-0 bg-black/85 flex justify-center items-center z-[999999] p-5 box-border">
            <div className={`bg-[#18181b] border-2 ${borderClass} rounded-[24px] p-8 w-full max-w-[400px] text-center shadow-[0_25px_50px_-12px_rgba(0,0,0,0.8)] shadow-[0_0_30px_var(--tw-shadow-color)] ${shadowClass}`}>

                <div className={`text-[4.5rem] mb-2.5 font-black drop-shadow-xl ${colorClass}`}>
                    ?
                </div>

                <h2 className={`${colorClass} text-3xl m-0 mb-4 uppercase font-black tracking-wide`}>
                    Підтвердження
                </h2>

                <p className="text-[#a1a1aa] text-lg mb-8 leading-relaxed">
                    {isOverwrite
                        ? 'Ви впевнені, що хочете ПЕРЕЗАПИСАТИ вже збережену зміну?'
                        : 'Ви впевнені, що хочете закрити зміну та відправити звіт керівництву?'}
                </p>

                <div className="flex flex-col gap-4">
                    <button
                        onClick={() => {
                            setModalConfig({ show: false, type: null });
                            executeCloseShift();
                        }}
                        className={`p-4 rounded-2xl border-none ${bgClass} text-white text-lg font-black cursor-pointer uppercase transition-transform active:scale-95`}
                    >
                        Так, відправити
                    </button>

                    <button
                        onClick={() => setModalConfig({ show: false, type: null })}
                        className="p-4 rounded-2xl border-none bg-[#27272a] hover:bg-[#3f3f46] text-white text-lg font-black cursor-pointer uppercase transition-colors"
                    >
                        Ні, скасувати
                    </button>
                </div>
            </div>
        </div>
    );

    return createPortal(modalContent, document.body);
}