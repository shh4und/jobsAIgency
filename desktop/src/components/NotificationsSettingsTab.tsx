import { Bell, Monitor, RotateCcw, Send, Volume2 } from "lucide-react";
import {
  NOTIFICATION_EVENT_CATEGORIES,
  resetNotificationPrefs,
  sendTestNotification,
  updateNotificationPrefs,
  useNotifications,
  type DesktopNotifyMode,
} from "../lib/notifications";
import { Select } from "./Select";

export function NotificationsSettingsTab() {
  const { prefs } = useNotifications();

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
            Notificações &amp; Central de Alertas
          </h2>
          <p className="editorial-byline mt-0.5 text-xs">
            Configure alertas in-app, notificações nativas do sistema operacional,
            som sutil e quais eventos do pipeline devem notificar você.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => sendTestNotification()}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90"
          >
            <Send className="h-3.5 w-3.5" />
            <span>Enviar notificação de teste</span>
          </button>

          <button
            type="button"
            onClick={() => resetNotificationPrefs()}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>Restaurar padrões</span>
          </button>
        </div>
      </div>

      {/* Delivery Channels */}
      <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4 space-y-4">
        <div className="flex items-center gap-2 border-b border-hairline pb-2.5">
          <Bell className="h-4 w-4 text-accent" />
          <h3 className="text-sm font-semibold text-ink-primary">
            Canais de entrega
          </h3>
        </div>

        <label className="flex cursor-pointer items-center justify-between gap-4">
          <div>
            <p className="text-xs font-medium text-ink-primary">
              Toasts empilháveis na interface (In-App)
            </p>
            <p className="text-[0.6875rem] text-ink-secondary">
              Exibe até 3 avisos simultâneos no canto inferior direito enquanto o app está aberto.
            </p>
          </div>
          <input
            type="checkbox"
            checked={prefs.inAppEnabled}
            onChange={(e) =>
              updateNotificationPrefs({ inAppEnabled: e.target.checked })
            }
            aria-label="Ativar notificações in-app"
            className="h-4 w-4 accent-accent"
          />
        </label>

        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-hairline pt-3">
          <div className="flex items-start gap-2">
            <Monitor className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" />
            <div>
              <label
                htmlFor="desktop-notify-mode"
                className="text-xs font-medium text-ink-primary"
              >
                Notificações nativas do sistema (Desktop / Tauri)
              </label>
              <p className="text-[0.6875rem] text-ink-secondary">
                Escolha quando disparar alertas nativos do SO para eventos críticos.
              </p>
            </div>
          </div>
          <Select
            id="desktop-notify-mode"
            aria-label="Modo de notificação desktop"
            value={prefs.desktopMode}
            onChange={(e) =>
              updateNotificationPrefs({
                desktopMode: e.target.value as DesktopNotifyMode,
              })
            }
            className="min-w-[240px] rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
          >
            <option value="unfocused">
              Apenas quando janela estiver fora de foco
            </option>
            <option value="always">Sempre enviar notificação nativa</option>
            <option value="off">Desativado</option>
          </Select>
        </div>

        <label className="flex cursor-pointer items-center justify-between gap-4 border-t border-hairline pt-3">
          <div className="flex items-start gap-2">
            <Volume2 className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" />
            <div>
              <p className="text-xs font-medium text-ink-primary">
                Som sutil de alerta (Web Audio)
              </p>
              <p className="text-[0.6875rem] text-ink-secondary">
                Reproduz um toque discreto ao receber novos alertas habilitados.
              </p>
            </div>
          </div>
          <input
            type="checkbox"
            checked={prefs.soundEnabled}
            onChange={(e) =>
              updateNotificationPrefs({ soundEnabled: e.target.checked })
            }
            aria-label="Ativar som sutil de notificações"
            className="h-4 w-4 accent-accent"
          />
        </label>
      </section>

      {/* Per-event toggles */}
      <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4 space-y-3">
        <div className="border-b border-hairline pb-2.5">
          <h3 className="text-sm font-semibold text-ink-primary">
            Tipos de eventos monitorados
          </h3>
          <p className="mt-0.5 text-[0.6875rem] text-ink-secondary">
            Desative categorias que você prefere acompanhar apenas nos painéis.
          </p>
        </div>

        <div className="divide-y divide-hairline">
          {NOTIFICATION_EVENT_CATEGORIES.map((cat) => (
            <label
              key={cat.id}
              className="flex cursor-pointer items-center justify-between gap-4 py-2.5 first:pt-1 last:pb-1"
            >
              <div>
                <p className="text-xs font-medium text-ink-primary">
                  {cat.label}
                </p>
                <p className="text-[0.6875rem] text-ink-secondary">
                  {cat.description}
                </p>
              </div>
              <input
                type="checkbox"
                checked={prefs.events[cat.id]}
                onChange={(e) =>
                  updateNotificationPrefs({
                    events: { [cat.id]: e.target.checked },
                  })
                }
                aria-label={`Notificar: ${cat.label}`}
                className="h-4 w-4 accent-accent"
              />
            </label>
          ))}
        </div>
      </section>
    </div>
  );
}
