"""
app.py — Main entrypoint: CLI + supervisor + dashboard + telegram.
"""
from __future__ import annotations
import asyncio
import sys
from typing import Optional

import typer

cli = typer.Typer(
    name="agentrt",
    help="Local Multi-Agent Runtime",
    add_completion=False,
)
agents_cli = typer.Typer(help="Manage agents")
cli.add_typer(agents_cli, name="agents")


# ── Agent setup helper ────────────────────────────────────────────────────────

def _register_default_agents() -> None:
    """Register the three default agents."""
    import json
    from src.supervisor.manager import get_manager, AgentConfig
    from src.config import CONFIG_DIR

    mgr = get_manager()

    # Load persisted runtime config if available
    runtime_cfg: dict = {}
    runtime_path = CONFIG_DIR / "runtime.json"
    if runtime_path.exists():
        try:
            runtime_cfg = json.loads(runtime_path.read_text(encoding="utf-8"))
        except Exception:
            runtime_cfg = {}

    def _tools(agent_id: str, default_enabled: list, default_disabled: list):
        if agent_id in runtime_cfg:
            return (
                runtime_cfg[agent_id].get("tools_enabled", default_enabled),
                runtime_cfg[agent_id].get("tools_disabled", default_disabled),
            )
        return default_enabled, default_disabled

    # Router
    re, rd = _tools("router", ["read_file", "list_dir"], ["http_get", "shell"])
    mgr.register(AgentConfig(
        id="router",
        name="Router",
        role="router",
        tools_enabled=re,
        tools_disabled=rd,
    ))

    # Research
    re, rd = _tools("research", ["read_file", "list_dir"], ["http_get", "shell"])
    mgr.register(AgentConfig(
        id="research",
        name="Research",
        role="research",
        tools_enabled=re,
        tools_disabled=rd,
    ))

    # Trader
    re, rd = _tools("trader", ["read_file", "list_dir"], ["http_get", "shell"])
    mgr.register(AgentConfig(
        id="trader",
        name="Trader",
        role="trader",
        tools_enabled=re,
        tools_disabled=rd,
    ))


# ── Background task runners ───────────────────────────────────────────────────

async def _run_supervisor() -> None:
    from src.supervisor.manager import get_manager
    mgr = get_manager()
    await mgr.start_all()


async def _run_dashboard(host: str, port: int) -> None:
    import uvicorn
    from src.dashboard.server import create_app
    app = create_app()
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        loop="asyncio",
    )
    server = uvicorn.Server(config)
    await server.serve()


async def _run_telegram(stop_event: asyncio.Event) -> None:
    from src.telegram.bot import run_bot
    await run_bot(stop_event)


# ── Main run logic ────────────────────────────────────────────────────────────

async def _main(
    with_telegram: bool = False,
    with_dashboard: bool = True,
    host: str = "127.0.0.1",
    port: int = 8080,
) -> None:
    from src.config import get_settings
    from src.supervisor.events import get_bus, Event, EventType

    cfg = get_settings()
    bus = get_bus()

    if not cfg.anthropic_api_key:
        typer.echo("ERROR: ANTHROPIC_API_KEY not set. Add it to .env", err=True)
        raise typer.Exit(1)

    _register_default_agents()
    await _run_supervisor()

    bus.log("Runtime started", level="info")
    await bus.publish(Event(type=EventType.SYSTEM, data={"message": "Runtime online"}))

    tasks = []
    stop_event = asyncio.Event()

    if with_dashboard:
        typer.echo(f"Dashboard: http://{host}:{port}")
        tasks.append(asyncio.create_task(_run_dashboard(host, port), name="dashboard"))

    if with_telegram:
        typer.echo("Starting Telegram polling...")
        tasks.append(asyncio.create_task(_run_telegram(stop_event), name="telegram"))

    if not tasks:
        typer.echo("Nothing to run. Use --telegram and/or --dashboard flags.")
        return

    try:
        await asyncio.gather(*tasks)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        stop_event.set()
        from src.supervisor.manager import get_manager
        await get_manager().stop_all()
        typer.echo("\nShutdown complete.")


# ── CLI commands ──────────────────────────────────────────────────────────────

@cli.command("run")
def run(
    telegram: bool = typer.Option(False, "--telegram", "-t", help="Enable Telegram bot"),
    dashboard: bool = typer.Option(True, "--dashboard/--no-dashboard", help="Enable web dashboard"),
    host: str = typer.Option("127.0.0.1", "--host", help="Dashboard host"),
    port: int = typer.Option(8080, "--port", "-p", help="Dashboard port"),
):
    """Start supervisor + dashboard + optional Telegram."""
    asyncio.run(_main(with_telegram=telegram, with_dashboard=dashboard, host=host, port=port))


@cli.command("run-dashboard")
def run_dashboard(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8080, "--port", "-p"),
):
    """Start dashboard + supervisor only."""
    asyncio.run(_main(with_telegram=False, with_dashboard=True, host=host, port=port))


@cli.command("run-telegram")
def run_telegram(
    dashboard: bool = typer.Option(False, "--dashboard", help="Also start dashboard"),
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8080, "--port", "-p"),
):
    """Start Telegram bot + supervisor."""
    asyncio.run(_main(with_telegram=True, with_dashboard=dashboard, host=host, port=port))


# ── Agents sub-commands ───────────────────────────────────────────────────────

@agents_cli.command("list")
def agents_list():
    """List registered agents via the running dashboard API."""
    import httpx
    try:
        r = httpx.get("http://127.0.0.1:8080/api/agents", timeout=5)
        agents = r.json()
        for a in agents:
            typer.echo(f"  {a['id']:<12}  {a['name']:<12}  [{a['state']}]  msgs={a['msgs_in']}/{a['msgs_out']}")
    except Exception as e:
        typer.echo(f"Cannot connect to dashboard: {e}", err=True)
        raise typer.Exit(1)


@agents_cli.command("start")
def agents_start(agent_id: str = typer.Argument(...)):
    """Start an agent."""
    import httpx
    try:
        r = httpx.post(f"http://127.0.0.1:8080/api/agents/{agent_id}/start", timeout=10)
        typer.echo(r.json())
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@agents_cli.command("stop")
def agents_stop(agent_id: str = typer.Argument(...)):
    """Stop an agent."""
    import httpx
    try:
        r = httpx.post(f"http://127.0.0.1:8080/api/agents/{agent_id}/stop", timeout=10)
        typer.echo(r.json())
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@agents_cli.command("restart")
def agents_restart(agent_id: str = typer.Argument(...)):
    """Restart an agent."""
    import httpx
    try:
        r = httpx.post(f"http://127.0.0.1:8080/api/agents/{agent_id}/restart", timeout=10)
        typer.echo(r.json())
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@agents_cli.command("logs")
def agents_logs(agent_id: str = typer.Argument(...), n: int = typer.Option(50, "--n")):
    """Tail logs for an agent."""
    import httpx
    try:
        r = httpx.get(f"http://127.0.0.1:8080/api/agents/{agent_id}/logs?n={n}", timeout=5)
        for entry in r.json():
            typer.echo(f"[{entry.get('level','info'):5}] {entry.get('msg','')}")
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@agents_cli.command("memory-clear")
def agents_memory_clear(agent_id: str = typer.Argument(...)):
    """Clear memory for an agent."""
    import httpx
    try:
        r = httpx.post(f"http://127.0.0.1:8080/api/agents/{agent_id}/memory/clear", timeout=5)
        typer.echo(r.json())
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)


@cli.command("gex")
def gex(
    root: str = typer.Argument("QQQ", help="Option root on CBOE (QQQ, SPY, SPX, NDX…)"),
    expiry: str = typer.Option("next", "--expiry", "-e", help="next | all | week | YYMMDD[,YYMMDD]"),
    strikes: int = typer.Option(25, "--strikes", "-n", help="Strikes each side of spot to consider"),
    rows: int = typer.Option(10, "--rows", help="Strikes each side of spot to print"),
    rank: str = typer.Option("oi", "--rank", help="Wall ranking: oi (default) | gex (gamma-weighted)"),
    scale: float = typer.Option(0.0, "--scale", "-s", help="Also print levels scaled to this chart price (e.g. current MNQ)"),
    scale_label: str = typer.Option("MNQ", "--scale-label"),
    json_out: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Dealer gamma levels (flip, call/put walls) from CBOE's free delayed chain."""
    import json
    from src.options import fetch_chain, compute_levels, format_report, levels_to_dict
    from src.options.gex import resolve_expiries

    async def _go():
        chain = await fetch_chain(root)
        exps = resolve_expiries(chain, expiry)
        if not exps:
            raise ValueError(f"No expiry matches '{expiry}' for {chain.symbol}")
        return compute_levels(chain, exps, strikes_each_side=strikes, rank=rank)

    try:
        lv = asyncio.run(_go())
    except Exception as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1)
    if json_out:
        typer.echo(json.dumps(levels_to_dict(lv), indent=2))
    else:
        typer.echo(format_report(lv, rows_each_side=rows, scale=scale, scale_label=scale_label))


if __name__ == "__main__":
    cli()
