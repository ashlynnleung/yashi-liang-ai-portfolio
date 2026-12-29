# main.py
#!/usr/bin/env python3
"""
设计规范RAG系统 - 模板驱动版
"""

import sys
import argparse
from pathlib import Path

from rag_engine import OllamaRAG
from template_manager import TemplateManager
from report_generator import ReportGenerator
from intent_router import IntentRouter


def print_banner():
    print("""
╔══════════════════════════════════════════════════════════════╗
║                                                              ║
║     设计规范RAG系统 - 模板驱动版                             ║
║     Template-Driven RAG for Design Specifications           ║
║                                                              ║
║     特点：模板驱动检索 | 分章节生成 | 规范知识库             ║
║                                                              ║
╚══════════════════════════════════════════════════════════════╝
    """)


def print_help():
    print("""
📖 使用说明
============

【报告生成】
  python main.py --report <模板名> --project <项目名>
  
  示例:
    python main.py --report design_guideline --project "某住宅项目"

【模板管理】
  python main.py --list-templates           # 列出所有模板
  python main.py --preview <模板名>         # 预览模板信息
  python main.py --reload-templates         # 热重载模板

【知识库管理】
  python main.py --loadlib                  # 加载library目录
  python main.py --load <路径>              # 加载单个文档

【交互模式】
  python main.py                            # 进入交互模式

【可用模板】
  - design_guideline : 设计指引报告（抗震、混凝土、荷载）
  - inspection      : 验收检查报告
  - calculation     : 计算书
    """)


def main():
    parser = argparse.ArgumentParser(description='设计规范RAG系统')
    parser.add_argument('--report', '-r', type=str, help='生成报告（指定模板名）')
    parser.add_argument('--project', '-p', type=str, default='', help='项目名称')
    parser.add_argument('--list-templates', action='store_true', help='列出所有模板')
    parser.add_argument('--preview', type=str, help='预览模板信息')
    parser.add_argument('--reload-templates', action='store_true', help='热重载模板')
    parser.add_argument('--loadlib', action='store_true', help='加载library知识库')
    parser.add_argument('--load', type=str, help='加载文档或目录')
    parser.add_argument('--stats', action='store_true', help='显示系统统计')
    
    args = parser.parse_args()
    
    print_banner()
    
    # 初始化系统
    print("\n🔧 正在初始化系统...")
    
    try:
        rag_engine = OllamaRAG(
            embedding_model="BAAI/bge-large-zh-v1.5",
            ollama_model="qwen2.5:7b",
            ollama_host="http://localhost:11434",
            library_dir="./library",
            report_output_dir="./reports"
        )
        
        template_manager = TemplateManager(templates_dir="./templates")
        report_generator = ReportGenerator(rag_engine, template_manager)
        
    except Exception as e:
        print(f"\n❌ 初始化失败: {e}")
        print("\n请确保:")
        print("  1. Ollama已运行: ollama serve")
        print("  2. 模型已下载: ollama pull qwen2.5:7b")
        sys.exit(1)
    
    # 处理命令
    if args.list_templates:
        templates = report_generator.list_templates()
        print(f"\n📋 可用模板:")
        for t in templates:
            info = report_generator.preview_template(t)
            if 'description' in info:
                print(f"   - {t}: {info['description']}")
            else:
                print(f"   - {t}")
        return
    
    if args.preview:
        info = report_generator.preview_template(args.preview)
        print(f"\n📖 模板信息: {args.preview}")
        print("="*40)
        for key, value in info.items():
            print(f"   {key}: {value}")
        return
    
    if args.reload_templates:
        template_manager.reload()
        print("✅ 模板已重新加载")
        return
    
    if args.loadlib:
        rag_engine.load_library()
        print("✅ 知识库加载完成")
        return
    
    if args.load:
        rag_engine.load_document(args.load)
        print("✅ 文档加载完成")
        return
    
    if args.stats:
        stats = rag_engine.get_stats()
        print(f"\n📊 系统统计:")
        print(f"   已加载文档: {stats['loaded_documents']}")
        print(f"   文档切片: {stats['total_chunks']}")
        if stats['loaded_files']:
            print(f"   文件列表:")
            for f in stats['loaded_files'][:10]:
                print(f"     - {f}")
        return
    
    if args.report:
        # 生成报告
        result = report_generator.generate(
            template_name=args.report,
            project_name=args.project
        )
        
        if result.get('success'):
            print(f"\n✅ 报告生成成功!")
            print(f"   文件: {result['report_path']}")
        else:
            print(f"\n❌ 报告生成失败: {result.get('error')}")
        return
    
    router = IntentRouter()

    # 交互模式
    print("\n💡 智能助手已启动")
    print("   你可以直接说：我在做xx项目，需要栏杆设计指引")
    print("   或输入 /help 查看帮助\n")
    
    while True:
        try:
            user_input = input("\n🔍 > ").strip()
            
            if not user_input:
                continue
            
            # 处理命令（以/开头的）
            if user_input.startswith('/'):
                cmd = user_input.lower()
    
                if cmd == '/help':
                    print_help()
                elif cmd in ['/exit', '/quit']:
                    print("\n👋 再见!")
                    break
                elif cmd == '/templates':
                    templates = report_generator.list_templates()
                    print(f"\n📋 可用模板: {templates}")
                elif cmd == '/reload':
                    template_manager.reload()
                    print("✅ 模板已重新加载")
                elif cmd == '/stats':
                    stats = rag_engine.get_stats()
                    print(f"\n📊 系统统计:")
                    print(f"   已加载文档: {stats['loaded_documents']}")
                    print(f"   文档切片: {stats['total_chunks']}")
                elif cmd == '/loadlib':
                    rag_engine.load_library()
                    print("✅ 知识库加载完成")
                else:
                    print(f"未知命令: {user_input}，输入 /help 查看帮助")
                continue
            
            # 自然语言处理
            intent = router.parse(user_input)
            
            if intent.intent_type == "report_generation" and intent.confidence > 0.6:
                # 报告生成意图
                print(f"\n📋 识别到报告生成请求")
                print(f"   专题: {intent.topic}")
                print(f"   项目: {intent.project_name or '未指定'}")
                print(f"   任务: {intent.task}")
                
                # 检查是否有对应模板
                template_name = f"{intent.topic}_guide" if intent.topic else None
                available_templates = report_generator.list_templates()
                
                if template_name and template_name in available_templates:
                    print(f"   ✅ 找到匹配模板: {template_name}")

                    # 询问输出格式
                    print(f"\n   请选择输出格式:")
                    print(f"     1. Word 文档 (.docx) - 推荐")
                    print(f"     2. PPT 演示文稿 (.pptx)")
                    print(f"     3. 两者都生成")
                    
                    fmt_choice = input("   请选择 (1-3，默认1): ").strip()
                    fmt_map = {
                        "1": ["docx"],
                        "2": ["pptx"],
                        "3": ["docx", "pptx"]
                    }
                    output_formats = fmt_map.get(fmt_choice, ["docx"])

                    print(f"   🔄 正在生成报告...")
                    
                    result = report_generator.generate(
                        template_name=template_name,
                        project_name=intent.project_name or "设计项目",
                        output_formats=output_formats
                    )
                    
                    if result.get('success'):
                        print(f"\n✅ 报告已生成: {result['report_path']}")
                    else:
                        print(f"\n❌ 生成失败: {result.get('error')}")
                else:
                    print(f"   ⚠️ 未找到专题模板: {template_name}")
                    print(f"   可用模板: {available_templates}")
                    print(f"   🔄 降级为自由问答模式...")
                    
                    # 降级：直接检索回答
                    results = rag_engine.hybrid_search(user_input, top_k=3)
                    for chunk, score in results[:2]:
                        print(f"\n[相关度: {score:.2f}]")
                        print(chunk.content[:300])
                        print("-" * 40)
            else:
                # 自由问答模式
                print(f"\n🔍 自由问答模式")
                results = rag_engine.hybrid_search(user_input, top_k=3)
                
                if results:
                    for chunk, score in results[:2]:
                        print(f"\n[来源: {chunk.metadata.get('source', '未知')}]")
                        print(chunk.content[:400])
                        print("-" * 40)

                    for chunk, score in results[:3]:
                        source = chunk.metadata.get('source', '未知来源')
                        # 尝试提取规范编号
                        import re
                        spec_match = re.search(r'(GB\s*\d+[-–]\d+)', chunk.content)
                        if spec_match:
                            source = f"{spec_match.group(1)} - {source}"
                        
                        print(f"\n📄 [来源: {source}]")
                        print(f"   相关度: {score:.2f}")
                        print(f"   内容: {chunk.content[:500]}")
                        print("-" * 50)
                else:
                    print("未找到相关内容")
                    
        except KeyboardInterrupt:
            print("\n👋 再见!")
            break
        except Exception as e:
            print(f"❌ 错误: {e}")


if __name__ == "__main__":
    main()