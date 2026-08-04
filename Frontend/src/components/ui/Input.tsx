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
                    <label htmlFor={inputId} className="text-[0.75rem] text-[#a1a1aa] font-black uppercase tracking-wider ml-6">
                        {label}
                    </label>
                )}

                <input
                    ref={ref}
                    id={inputId}
                    // Сделали тоньше (py-3, text-base) и добавили большой отступ слева (pl-10)
                    className={`w-full pl-10 pr-6 py-3 text-base rounded-full border bg-[#121214] text-white outline-none focus:outline-none focus:ring-0 transition-all duration-300 placeholder:text-[#52525b] disabled:opacity-50
                    ${error
                        ? 'border-red-500/30 focus:border-red-500/50 focus:shadow-[0_0_10px_rgba(239,68,68,0.1)]'
                        : 'border-[#27272a] focus:border-[#eab308]/30 focus:shadow-[0_0_15px_rgba(234,179,8,0.08)]'
                    }
                    ${className}`}
                    {...props}
                />
            </div>
        );
    }
);

Input.displayName = 'Input';