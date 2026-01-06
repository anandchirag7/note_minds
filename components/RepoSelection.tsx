import React from 'react';
import { Package, LineChart, Layout, ShieldCheck, ShoppingCart, Truck, User, ArrowRight } from 'lucide-react';

interface RepoSelectionProps {
    onSelect: (repo: string) => void;
}

const BUSINESS_UNITS = [
    { id: 'supply planning', name: 'Supply Planning', icon: Package, color: 'bg-blue-500', description: 'Manage inventory and production schedules' },
    { id: 'demand planning', name: 'Demand Planning', icon: LineChart, color: 'bg-emerald-500', description: 'Forecast future customer demand' },
    { id: 'product design', name: 'Product Design', icon: Layout, color: 'bg-purple-500', description: 'Collaborate on product innovation' },
    { id: 'control tower', name: 'Control Tower', icon: ShieldCheck, color: 'bg-indigo-500', description: 'End-to-end visibility and monitoring' },
    { id: 'order to cash', name: 'Order to Cash', icon: ShoppingCart, color: 'bg-amber-500', description: 'Order fulfillment and billing cycle' },
    { id: 'procure to pay', name: 'Procure to Pay', icon: Truck, color: 'bg-rose-500', description: 'Sourcing and accounts payable' },
    { id: 'personal', name: 'Personal Repo', icon: User, color: 'bg-slate-500', description: 'Your private workspace and notes' },
];

export const RepoSelection: React.FC<RepoSelectionProps> = ({ onSelect }) => {
    return (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-sm animate-in fade-in duration-300">
            <div className="w-full max-w-4xl bg-white rounded-3xl shadow-2xl overflow-hidden animate-in zoom-in-95 duration-300">
                <div className="p-8 border-b border-slate-100 bg-slate-50/50">
                    <h2 className="text-2xl font-bold text-slate-900">Choose Your Workspace</h2>
                    <p className="text-slate-500 mt-1">Select a business unit repository to start or continue your work</p>
                </div>

                <div className="p-8">
                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
                        {BUSINESS_UNITS.map((bu) => (
                            <button
                                key={bu.id}
                                onClick={() => onSelect(bu.id)}
                                className="group relative flex flex-col items-start p-6 bg-white border border-slate-200 rounded-2xl transition-all duration-300 hover:border-indigo-500 hover:shadow-xl hover:shadow-indigo-500/10 text-left"
                            >
                                <div className={`${bu.color} p-3 rounded-xl text-white mb-4 shadow-lg group-hover:scale-110 transition-transform duration-300`}>
                                    <bu.icon size={24} />
                                </div>
                                <h3 className="text-lg font-bold text-slate-800 group-hover:text-indigo-600 transition-colors">{bu.name}</h3>
                                <p className="text-sm text-slate-500 mt-2 line-clamp-2">{bu.description}</p>
                                <div className="mt-4 flex items-center text-xs font-semibold text-indigo-600 opacity-0 group-hover:opacity-100 transition-all transform translate-x-[-10px] group-hover:translate-x-0">
                                    <span>Enter Repository</span>
                                    <ArrowRight size={14} className="ml-1" />
                                </div>
                            </button>
                        ))}
                    </div>
                </div>

                <div className="px-8 py-6 bg-slate-50 border-t border-slate-100 flex justify-between items-center">
                    <p className="text-sm text-slate-500 italic">Need a new business unit? Contact your administrator.</p>
                    <button
                        onClick={() => onSelect('personal')}
                        className="text-sm font-semibold text-indigo-600 hover:text-indigo-700 underline underline-offset-4"
                    >
                        Start a Personal Repo
                    </button>
                </div>
            </div>
        </div>
    );
};
