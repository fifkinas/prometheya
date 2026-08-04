import React, { forwardRef, useId } from 'react';

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
    label?: string;
    error?: string;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
    ({ label, error, className = '', id, ...props }, ref) => {
        const generatedId = useId();
        const inputId = id || generatedId;

        return (
            <div className="flex flex-col gap-1.5 w-full">
                {label && (
                    <label htmlFor={inputId} className="text-xs text-[#a1a1aa] font-black uppercase tracking-wider pl-2">
                        {label}
                    </label>
                )}

                <input
                    ref={ref}
                    id={inputId}
                    // 🔥 ФИКС: Компактная высота, правильные отступы внутри (px-5), идеальное закругление
                    className={`w-full px-5 py-3.5 text-base rounded-2xl border bg-[#121214] text-white outline-none focus:ring-0 transition-all placeholder:text-[#52525b] disabled:opacity-50
                    ${error
                        ? 'border-red-500/50 focus:border-red-500 shadow-sm'
                        : 'border-[#27272a] focus:border-[#eab308]/50 focus:shadow-[0_0_15px_rgba(234,179,8,0.1)]'
                    }
                    ${className}`}
                    {...props}
                />
            </div>
        );
    }
);

Input.displayName = 'Input';