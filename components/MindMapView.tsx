import React, { useState, useCallback, useEffect, useRef } from 'react';
import ReactFlow, {
    Background,
    Controls,
    MiniMap,
    useNodesState,
    useEdgesState,
    addEdge,
    Connection,
    Edge,
    Position,
    MarkerType,
    Node as FlowNode,
    Handle,
} from 'reactflow';
import 'reactflow/dist/style.css';
import dagre from 'dagre';
import { Source, MindMapData } from '../types';
import { fetchMindMap } from '../services/api';
import { Loader2, Sparkles, Network, Info, X, ZoomIn, ZoomOut, Maximize, ChevronDown, Minus, Plus } from 'lucide-react';

interface MindMapViewProps {
    sources: Source[];
    buId: string;
}

type LayoutDirection = 'horizontal' | 'vertical';

// Helper for ID generation fallback
const generateId = () => {
    if (typeof crypto !== 'undefined' && crypto.randomUUID) {
        return crypto.randomUUID();
    }
    return Math.random().toString(36).substring(2, 15) + Date.now().toString(36);
};

// --- TREE VIEW COMPONENTS ---
const TreeViewNode: React.FC<{
    data: MindMapData;
    direction: LayoutDirection;
    depth?: number;
    isRoot?: boolean;
}> = ({ data, direction, depth = 0, isRoot }) => {
    const [isExpanded, setIsExpanded] = useState(true);
    const [showInfo, setShowInfo] = useState(false);
    const nodeRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        const handleClickOutside = (event: MouseEvent) => {
            if (nodeRef.current && !nodeRef.current.contains(event.target as Node)) {
                setShowInfo(false);
            }
        };
        if (showInfo) document.addEventListener('mousedown', handleClickOutside);
        return () => document.removeEventListener('mousedown', handleClickOutside);
    }, [showInfo]);

    const hasChildren = data.children && data.children.length > 0;
    const isHorizontal = direction === 'horizontal';

    return (
        <div className={`flex ${isHorizontal ? 'items-center' : 'flex-col items-center'}`}>
            <div className="relative flex items-center justify-center" ref={nodeRef}>
                <div className={`
                    relative z-10 flex flex-col justify-center px-4 py-3 rounded-xl border shadow-sm transition-all select-none
                    ${isRoot
                        ? 'bg-indigo-600 text-white border-indigo-500 shadow-indigo-200 shadow-lg min-w-[180px]'
                        : 'bg-white hover:border-indigo-300 hover:shadow-md min-w-[160px] max-w-[240px]'
                    }
                    ${depth === 1 && !isRoot ? 'border-indigo-100 text-indigo-900' : ''}
                    ${depth > 1 ? 'border-slate-200 text-slate-700' : ''}
                `}>
                    <div className="flex items-center justify-between gap-2">
                        <span className={`font-semibold text-sm ${isRoot ? 'text-base' : ''} leading-tight`}>
                            {data.label}
                        </span>
                        <button
                            onClick={(e) => { e.stopPropagation(); setShowInfo(!showInfo); }}
                            className={`shrink-0 p-1 rounded-full hover:bg-black/10 transition-colors ${isRoot ? 'text-indigo-100' : 'text-slate-400'}`}
                        >
                            <Info size={14} />
                        </button>
                    </div>
                </div>

                {showInfo && (
                    <div className="absolute top-full left-1/2 -translate-x-1/2 mt-3 w-72 bg-white/95 backdrop-blur-sm rounded-xl shadow-xl border border-slate-200/60 p-5 z-50 animate-in fade-in zoom-in-95 slide-in-from-top-2 duration-200">
                        <div className="flex justify-between items-start mb-2">
                            <h4 className="font-bold text-slate-800 text-sm">{data.label}</h4>
                            <button onClick={() => setShowInfo(false)} className="text-slate-400 hover:text-slate-600 p-1 hover:bg-slate-100 rounded-full"><X size={14} /></button>
                        </div>
                        <p className="text-sm text-slate-600 leading-relaxed font-normal">{data.description || "No specific details available."}</p>
                        <div className="absolute -top-1.5 left-1/2 -translate-x-1/2 w-3 h-3 bg-white border-t border-l border-slate-200/60 transform rotate-45"></div>
                    </div>
                )}

                {hasChildren && (
                    <button
                        onClick={() => setIsExpanded(!isExpanded)}
                        className={`
                            absolute rounded-full flex items-center justify-center border z-20 transition-colors
                            ${isHorizontal ? '-right-3 top-1/2 -translate-y-1/2' : '-bottom-3 left-1/2 -translate-x-1/2'}
                            w-6 h-6 ${isExpanded ? 'bg-white border-slate-300 text-slate-500 hover:bg-slate-50' : 'bg-indigo-600 border-indigo-600 text-white'}
                        `}
                    >
                        {isExpanded ? <Minus size={12} /> : <Plus size={12} />}
                    </button>
                )}
            </div>

            {hasChildren && isExpanded && (
                <div className={`flex ${isHorizontal ? 'items-center' : 'flex-col items-center mt-8'}`}>
                    {/* Connector line for Horizontal View */}
                    {isHorizontal && <div className="w-8 h-px bg-slate-300"></div>}

                    {/* Connector line for Vertical View */}
                    {!isHorizontal && <div className="h-4 w-px bg-slate-300"></div>}

                    <div className={`flex ${isHorizontal ? 'flex-col' : 'px-4'}`}>
                        {data.children!.map((child, idx) => {
                            const isFirst = idx === 0;
                            const isLast = idx === data.children!.length - 1;
                            const isOnly = data.children!.length === 1;

                            return (
                                <div key={idx} className={`flex ${isHorizontal ? '' : 'flex-col'}`}>
                                    {/* Connector Logic */}
                                    <div className={`${isHorizontal ? 'w-6 relative shrink-0' : 'h-6 relative grow-0'}`}>
                                        {isHorizontal ? (
                                            <>
                                                <div className="absolute top-1/2 right-0 w-3 h-px bg-slate-300"></div>
                                                {!isOnly && (
                                                    <>
                                                        {!isFirst && <div className="absolute top-0 left-0 w-px h-1/2 bg-slate-300"></div>}
                                                        {!isLast && <div className="absolute top-1/2 left-0 w-px h-1/2 bg-slate-300"></div>}
                                                        {isFirst && <div className="absolute top-1/2 left-0 w-3 h-3 border-t border-l border-slate-300 rounded-tl-xl"></div>}
                                                        {isLast && <div className="absolute bottom-1/2 left-0 w-3 h-3 border-b border-l border-slate-300 rounded-bl-xl"></div>}
                                                        {!isFirst && !isLast && <div className="absolute top-1/2 left-0 w-3 h-px bg-slate-300"></div>}
                                                    </>
                                                )}
                                                {isOnly && <div className="absolute top-1/2 left-0 w-full h-px bg-slate-300"></div>}
                                            </>
                                        ) : (
                                            <>
                                                <div className="absolute left-1/2 bottom-0 w-px h-3 bg-slate-300"></div>
                                                {!isOnly && (
                                                    <>
                                                        {!isFirst && <div className="absolute left-0 top-0 h-px w-1/2 bg-slate-300"></div>}
                                                        {!isLast && <div className="absolute left-1/2 top-0 h-px w-1/2 bg-slate-300"></div>}
                                                        {isFirst && <div className="absolute left-1/2 top-0 h-3 w-3 border-t border-l border-slate-300 rounded-tl-xl"></div>}
                                                        {isLast && <div className="absolute right-1/2 top-0 h-3 w-3 border-t border-r border-slate-300 rounded-tr-xl"></div>}
                                                        {!isFirst && !isLast && <div className="absolute left-1/2 top-0 h-3 w-px bg-slate-300"></div>}
                                                    </>
                                                )}
                                                {isOnly && <div className="absolute left-1/2 top-0 h-full w-px bg-slate-300"></div>}
                                            </>
                                        )}
                                    </div>
                                    <TreeViewNode data={child} direction={direction} depth={depth + 1} />
                                </div>
                            );
                        })}
                    </div>
                </div>
            )}
        </div>
    );
};

// --- FLOW VIEW COMPONENTS ---
const FlowViewNode = ({ data }: { data: any }) => {
    const isRoot = data.isRoot;
    const direction = data.direction || 'horizontal';
    const isHorizontal = direction === 'horizontal';
    const [showInfo, setShowInfo] = useState(false);

    return (
        <div className={`
            relative p-4 rounded-2xl border shadow-xl transition-all duration-300 group
            ${isRoot
                ? 'bg-gradient-to-br from-indigo-600 via-indigo-500 to-indigo-400 text-white border-indigo-400 min-w-[200px] shadow-indigo-200'
                : 'bg-white/80 backdrop-blur-md border-slate-200 text-slate-800 min-w-[180px] hover:border-indigo-300 hover:shadow-indigo-100'
            }
            ${isRoot && isHorizontal ? 'scale-110' : ''}
        `}>
            {/* Target handle - where arrows come IN */}
            <Handle
                type="target"
                position={isHorizontal ? Position.Left : Position.Top}
                className={`!bg-indigo-300 !w-2 !h-2 ${isRoot ? 'hidden' : ''}`}
            />

            <div className="flex flex-col gap-1">
                <div className="flex items-center justify-between gap-2">
                    <span className={`font-bold leading-tight ${isRoot ? 'text-lg' : 'text-sm'}`}>{data.label}</span>
                    <button
                        onClick={(e) => { e.stopPropagation(); setShowInfo(!showInfo); }}
                        className={`p-1 rounded-full transition-colors ${isRoot ? 'text-indigo-100 hover:bg-white/10' : 'text-slate-400 hover:bg-slate-100'}`}
                    >
                        <Info size={14} />
                    </button>
                </div>
            </div>

            {showInfo && (
                <div className="absolute top-full left-0 mt-3 w-64 bg-white/95 backdrop-blur-lg rounded-2xl shadow-2xl border border-slate-200/50 p-4 z-50 animate-in fade-in zoom-in-95 slide-in-from-top-2 duration-200">
                    <div className="flex justify-between items-start mb-2">
                        <h4 className="font-bold text-slate-900 text-xs uppercase tracking-wider">Details</h4>
                        <button onClick={() => setShowInfo(false)} className="text-slate-400 hover:text-slate-600"><X size={14} /></button>
                    </div>
                    <p className="text-xs text-slate-600 leading-relaxed font-medium">{data.description || "Synthesizing source context..."}</p>
                </div>
            )}

            {/* Source handle - where arrows go OUT */}
            <Handle
                type="source"
                position={isHorizontal ? Position.Right : Position.Bottom}
                className="!bg-indigo-400 !w-2 !h-2"
            />
        </div>
    );
};

const nodeTypes = { mindmap: FlowViewNode };

// --- FLOW LAYOUT LOGIC ---
const nodeWidth = 240;
const nodeHeight = 80;

const getLayoutedElements = (nodes: FlowNode[], edges: Edge[], direction: LayoutDirection) => {
    const dagreGraph = new dagre.graphlib.Graph();
    dagreGraph.setDefaultEdgeLabel(() => ({}));

    const isHorizontal = direction === 'horizontal';
    dagreGraph.setGraph({
        rankdir: isHorizontal ? 'LR' : 'TB',
        nodesep: isHorizontal ? 50 : 100,
        ranksep: isHorizontal ? 100 : 150
    });

    nodes.forEach(node => {
        // Update node data with direction for dynamic handle positioning
        node.data = { ...node.data, direction };
        dagreGraph.setNode(node.id, { width: nodeWidth, height: nodeHeight });
    });

    edges.forEach(edge => dagreGraph.setEdge(edge.source, edge.target));

    dagre.layout(dagreGraph);

    nodes.forEach(node => {
        const n = dagreGraph.node(node.id);
        node.targetPosition = isHorizontal ? Position.Left : Position.Top;
        node.sourcePosition = isHorizontal ? Position.Right : Position.Bottom;
        node.position = { x: n.x - nodeWidth / 2, y: n.y - nodeHeight / 2 };
        return node;
    });
    return { nodes, edges };
};

const convertToFlowElements = (data: MindMapData, direction: LayoutDirection) => {
    const nodes: FlowNode[] = [];
    const edges: Edge[] = [];
    const traverse = (item: MindMapData, parentId: string | null = null, depth = 0) => {
        const id = generateId();
        nodes.push({
            id,
            type: 'mindmap',
            data: { label: item.label, description: item.description, isRoot: depth === 0, direction },
            position: { x: 0, y: 0 },
        });
        if (parentId) {
            edges.push({
                id: `e-${parentId}-${id}`,
                source: parentId,
                target: id,
                animated: true,
                style: { stroke: '#818cf8', strokeWidth: 2 },
                markerEnd: { type: MarkerType.ArrowClosed, color: '#818cf8' },
            });
        }
        if (item.children && Array.isArray(item.children)) {
            item.children.forEach(child => traverse(child, id, depth + 1));
        }
    };
    traverse(data);
    return getLayoutedElements(nodes, edges, direction);
};

export const MindMapView: React.FC<MindMapViewProps> = ({ sources, buId }) => {
    const [selectedSourceId, setSelectedSourceId] = useState<string>('');
    const [viewType, setViewType] = useState<'flow' | 'tree'>('flow');
    const [layoutDirection, setLayoutDirection] = useState<LayoutDirection>('horizontal');
    const [isLoading, setIsLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [rawMindMapData, setRawMindMapData] = useState<MindMapData | null>(null);
    const [zoom, setZoom] = useState(1);

    const [nodes, setNodes, onNodesChange] = useNodesState([]);
    const [edges, setEdges, onEdgesChange] = useEdgesState([]);

    const onConnect = useCallback((params: Connection | Edge) => setEdges((eds) => addEdge(params, eds)), [setEdges]);

    // Re-layout flow elements when direction changes
    useEffect(() => {
        if (rawMindMapData && viewType === 'flow') {
            const { nodes: layoutedNodes, edges: layoutedEdges } = convertToFlowElements(rawMindMapData, layoutDirection);
            setNodes([...layoutedNodes]);
            setEdges([...layoutedEdges]);
        }
    }, [layoutDirection, viewType]);

    const handleGenerate = async () => {
        if (!selectedSourceId) return;

        // With backend, we just need the ID to be selected

        setIsLoading(true);
        setError(null);
        setRawMindMapData(null);
        setNodes([]);
        setEdges([]);

        try {
            const data = await fetchMindMap(buId, selectedSourceId);
            if (!data || !data.label) {
                throw new Error("Invalid data received from model");
            }

            setRawMindMapData(data);
            const { nodes: layoutedNodes, edges: layoutedEdges } = convertToFlowElements(data, layoutDirection);
            setNodes(layoutedNodes);
            setEdges(layoutedEdges);
        } catch (err: any) {
            console.error("MindMap Generation Error:", err);
            setError(`Failed to generate: ${err.message || "Unknown error"}`);
        } finally {
            setIsLoading(false);
        }
    };

    if (sources.length === 0) {
        return (
            <div className="flex-1 flex flex-col items-center justify-center p-8 text-center text-slate-500">
                <div className="w-16 h-16 bg-slate-100 rounded-2xl flex items-center justify-center mb-4"><Network className="text-slate-400" size={32} /></div>
                <h3 className="text-lg font-medium text-slate-800 mb-2">No sources available</h3>
                <p>Add a source to generate a mind map.</p>
            </div>
        )
    }

    return (
        <div className="flex-1 flex flex-col h-full bg-[#f8fafc] relative overflow-hidden">
            <div className="p-4 bg-white/80 backdrop-blur-md border-b border-slate-200 shadow-sm z-20 flex flex-col md:flex-row items-center justify-between gap-4">
                <div className="flex items-center gap-3 w-full md:w-auto">
                    <div className="p-2 bg-indigo-50 text-indigo-600 rounded-xl shrink-0"><Network size={20} /></div>
                    <div>
                        <h2 className="font-bold text-slate-900">Knowledge Visualizer</h2>
                        <p className="text-[10px] uppercase font-bold text-slate-400 tracking-wider">Dual Perspective AI</p>
                    </div>
                </div>

                <div className="flex items-center gap-2 w-full md:w-auto">
                    <div className="flex items-center gap-1 bg-slate-100 p-1 rounded-xl">
                        <select
                            value={viewType}
                            onChange={(e) => setViewType(e.target.value as any)}
                            className="px-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs font-bold text-indigo-700 outline-none transition-all cursor-pointer shadow-sm"
                        >
                            <option value="flow">Interactive Graph</option>
                            <option value="tree">Structure Tree</option>
                        </select>
                        <select
                            value={layoutDirection}
                            onChange={(e) => setLayoutDirection(e.target.value as any)}
                            className="px-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs font-bold text-slate-600 outline-none transition-all cursor-pointer shadow-sm"
                        >
                            <option value="horizontal">Horizontal</option>
                            <option value="vertical">Vertical</option>
                        </select>
                    </div>

                    <select
                        value={selectedSourceId}
                        onChange={(e) => setSelectedSourceId(e.target.value)}
                        className="flex-1 md:w-48 px-4 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500/20 font-medium cursor-pointer"
                    >
                        <option value="" disabled>Select source...</option>
                        <option value="all">All Sources</option>
                        {sources.map(s => <option key={s.id} value={s.id}>{s.title}</option>)}
                    </select>
                    <button
                        onClick={handleGenerate}
                        disabled={!selectedSourceId || isLoading}
                        className="bg-indigo-600 text-white px-6 py-2 rounded-xl text-sm font-bold hover:bg-indigo-700 transition-all disabled:opacity-50 flex items-center gap-2 shadow-lg shadow-indigo-200 active:scale-95"
                    >
                        {isLoading ? <Loader2 size={16} className="animate-spin" /> : <Sparkles size={16} />}
                        GENERATE
                    </button>
                </div>
            </div>

            <div className="flex-1 relative bg-[#f8fafc] overflow-hidden">
                {isLoading && (
                    <div className="absolute inset-0 flex flex-col items-center justify-center bg-white/60 backdrop-blur-md z-30">
                        <div className="relative">
                            <div className="w-16 h-16 border-4 border-indigo-100 border-t-indigo-500 rounded-full animate-spin"></div>
                            <Sparkles className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 text-indigo-500 animate-pulse" size={20} />
                        </div>
                        <p className="mt-4 text-slate-800 font-bold text-sm tracking-tight">CRAFTING YOUR KNOWLEDGE GRAPH...</p>
                    </div>
                )}

                {error && (
                    <div className="absolute inset-0 flex flex-col items-center justify-center bg-red-50/50 backdrop-blur-sm z-30 text-red-500 text-center p-8">
                        <div className="bg-white p-6 rounded-2xl shadow-xl border border-red-100 max-w-md">
                            <h3 className="font-bold text-lg mb-2">Generation Failed</h3>
                            <p className="text-sm mb-4">{error}</p>
                            <button onClick={() => setError(null)} className="px-4 py-2 bg-red-500 text-white rounded-xl text-xs font-bold hover:bg-red-600">Dismiss</button>
                        </div>
                    </div>
                )}

                {!rawMindMapData && !isLoading && !error && (
                    <div className="absolute inset-0 flex flex-col items-center justify-center text-slate-400">
                        <div className="p-6 rounded-3xl bg-slate-100/50 border border-slate-200/50 mb-4 animate-bounce"><Network size={48} className="opacity-50" /></div>
                        <p className="font-bold text-sm tracking-tight text-slate-500">Pick a source to visualize connections</p>
                    </div>
                )}

                {rawMindMapData && viewType === 'flow' && (
                    <ReactFlow nodes={nodes} edges={edges} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect} nodeTypes={nodeTypes} fitView className="bg-dot-pattern">
                        <Background color="#e2e8f0" gap={20} />
                        <Controls className="!bg-white !border-slate-200 !shadow-lg" />
                        <MiniMap nodeColor={(n: any) => n.data.isRoot ? '#6366f1' : '#f1f5f9'} maskColor="rgba(241, 245, 249, 0.5)" className="!bg-white !border-slate-200 !rounded-xl !shadow-xl" />
                    </ReactFlow>
                )}

                {rawMindMapData && viewType === 'tree' && (
                    <div className="flex-1 overflow-auto p-12 relative h-full bg-slate-100/30">
                        {/* CSS Dot Background for Tree View */}
                        <div className="absolute inset-0 bg-dot-pattern opacity-50 z-0 pointer-events-none"></div>

                        <div className="absolute bottom-8 right-8 flex flex-col gap-2 bg-white rounded-lg shadow-lg border border-slate-100 p-1 z-30">
                            <button onClick={() => setZoom(z => Math.min(z + 0.1, 2))} className="p-2 hover:bg-slate-100 rounded-md text-slate-600"><ZoomIn size={20} /></button>
                            <button onClick={() => setZoom(z => Math.max(z - 0.1, 0.5))} className="p-2 hover:bg-slate-100 rounded-md text-slate-600"><ZoomOut size={20} /></button>
                            <button onClick={() => setZoom(1)} className="p-2 hover:bg-slate-100 rounded-md text-slate-600"><Maximize size={20} /></button>
                        </div>
                        <div className="min-w-max min-h-max p-10 flex items-center justify-center transition-transform origin-top-left ease-out duration-200 z-10 relative" style={{ transform: `scale(${zoom})`, transformOrigin: layoutDirection === 'horizontal' ? 'left center' : 'center top' }}>
                            <TreeViewNode data={rawMindMapData} direction={layoutDirection} isRoot={true} />
                        </div>
                    </div>
                )}
            </div>

            <style>{`
                .bg-dot-pattern { background-image: radial-gradient(#e2e8f0 1.5px, transparent 1.5px); background-size: 24px 24px; }
                .react-flow__edge-path { stroke-dasharray: 5; animation: dash 20s linear infinite; }
                @keyframes dash { from { stroke-dashoffset: 1000; } to { stroke-dashoffset: 0; } }
                .react-flow__handle { border: 2px solid white !important; }
            `}</style>
        </div>
    );
};
