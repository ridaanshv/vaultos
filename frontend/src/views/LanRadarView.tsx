import React, { useCallback, useEffect, useState } from 'react';
import { api, type LanDeviceItem } from '../api/client';
import { RadarIcon, RefreshIcon } from '../components/icons/VaultIcons';

interface LanRadarViewProps {
  isAdmin: boolean;
  onDataMutated: () => void;
}

export const LanRadarView: React.FC<LanRadarViewProps> = ({ isAdmin, onDataMutated }) => {
  const [devices, setDevices] = useState<LanDeviceItem[]>([]);
  const [onlineCount, setOnlineCount] = useState(0);
  const [familyHome, setFamilyHome] = useState<string[]>([]);
  const [lastScanAt, setLastScanAt] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [wolMac, setWolMac] = useState('');
  const [labelEdits, setLabelEdits] = useState<Record<string, string>>({});

  const loadDevices = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getLanDevices();
      setDevices(res.devices);
      setOnlineCount(res.online_count);
      setFamilyHome(res.family_home);
      setLastScanAt(res.last_scan_at);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load LAN Device Radar.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  const handleScan = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.scanLanSubnet();
      setNotice(`ARP sweep complete: ${res.online_count} device(s) online, ${res.new_unknown_count} new unknown MAC(s).`);
      await loadDevices();
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Subnet scan failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleWake = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.wakeLanDevice(wolMac.trim() || undefined);
      setNotice(`Sent ${res.packet_bytes}-byte Wake-on-LAN Magic Packet to ${res.mac_address}.`);
      onDataMutated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Wake-on-LAN failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleSleep = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.sleepMainPc();
      setNotice(res.message);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sleep Main PC failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleTrustChange = async (mac: string, trust: LanDeviceItem['trust_state']) => {
    setError(null);
    try {
      await api.updateLanDevice(mac, { trust_state: trust });
      setNotice(`Updated trust state for ${mac} to ${trust}.`);
      await loadDevices();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Update failed.');
    }
  };

  const handleSaveLabel = async (mac: string) => {
    const label = (labelEdits[mac] ?? '').trim();
    if (!label) return;
    setError(null);
    try {
      await api.updateLanDevice(mac, { custom_label: label });
      setNotice(`Saved label "${label}" for ${mac}.`);
      await loadDevices();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save label.');
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">LAN Device Radar (MOD-06)</h1>
          <p className="page-subtitle">
            Local subnet ARP presence tracker, unknown-MAC intruder alerting, and Layer-2 Wake-on-LAN Main PC Power Deck.
          </p>
        </div>
        <div className="btn-row">
          {isAdmin && (
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void handleScan()}>
              <RadarIcon size={15} /> {busy ? 'Scanning...' : 'Scan Subnet Now'}
            </button>
          )}
          <button type="button" className="btn" onClick={() => void loadDevices()}>
            <RefreshIcon size={15} /> Refresh
          </button>
        </div>
      </div>

      {notice && (
        <div className="notice-bar" role="status">
          {notice}
        </div>
      )}

      {error && (
        <div className="state-box state-error" role="alert">
          <strong>LAN Radar error:</strong> {error}
        </div>
      )}

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Devices Online</div>
          <div className="kpi-value">{onlineCount}</div>
          <div className="panel-meta">of {devices.length} known MAC(s)</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Who&apos;s Home</div>
          <div className="kpi-value" style={{ fontSize: '1.1rem' }}>
            {familyHome.length > 0 ? familyHome.join(', ') : 'None detected'}
          </div>
          <div className="panel-meta">Trusted &amp; Family presence</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Last ARP Sweep</div>
          <div className="kpi-value mono" style={{ fontSize: '0.95rem' }}>
            {lastScanAt || 'Pending'}
          </div>
          <div className="panel-meta">60s background interval</div>
        </div>
      </div>

      {isAdmin && (
        <section className="panel">
          <div className="panel-head">
            <h2 className="panel-title">Main PC Remote Power Deck (Wake-on-LAN &amp; Sleep)</h2>
          </div>
          <form className="inline-form" onSubmit={(e) => void handleWake(e)}>
            <input
              className="input mono"
              aria-label="Target MAC address for Wake-on-LAN"
              placeholder="Target MAC (e.g. AA:BB:CC:DD:EE:FF) or leave blank for Main PC"
              value={wolMac}
              onChange={(e) => setWolMac(e.target.value)}
            />
            <button type="submit" className="btn btn-primary" disabled={busy}>
              Send Wake-on-LAN
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => void handleSleep()}>
              Sleep Main PC
            </button>
          </form>
        </section>
      )}

      <section className="panel">
        <div className="panel-head">
          <h2 className="panel-title">Discovered LAN Devices</h2>
          <span className="panel-meta">{devices.length} record(s)</span>
        </div>

        {loading ? (
          <div className="state-box">Loading LAN devices...</div>
        ) : devices.length === 0 ? (
          <div className="state-box">
            <strong>No LAN devices recorded yet.</strong> Click Scan Subnet Now above to run an ARP sweep.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Status</th>
                  <th>MAC / IP</th>
                  <th>Vendor OUI</th>
                  <th>Label</th>
                  <th>Trust State</th>
                </tr>
              </thead>
              <tbody>
                {devices.map((d) => (
                  <tr key={d.mac_address}>
                    <td>
                      <span className={`tag-box ${d.is_currently_online === 1 ? 'tag-accent' : ''}`}>
                        {d.is_currently_online === 1 ? 'ONLINE' : 'OFFLINE'}
                      </span>
                    </td>
                    <td className="mono">
                      <div>{d.mac_address}</div>
                      <div className="panel-meta">{d.last_ip}</div>
                    </td>
                    <td>{d.vendor_oui || 'Unknown'}</td>
                    <td>
                      {isAdmin ? (
                        <div className="inline-form" style={{ gap: 6 }}>
                          <input
                            className="input"
                            style={{ minWidth: 120, padding: '6px 8px' }}
                            aria-label={`Custom label for ${d.mac_address}`}
                            value={labelEdits[d.mac_address] ?? d.custom_label ?? ''}
                            placeholder="Assign label..."
                            onChange={(e) =>
                              setLabelEdits((prev) => ({ ...prev, [d.mac_address]: e.target.value }))
                            }
                          />
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleSaveLabel(d.mac_address)}
                          >
                            Save
                          </button>
                        </div>
                      ) : (
                        d.custom_label || 'Member Device'
                      )}
                    </td>
                    <td>
                      {isAdmin ? (
                        <select
                          className="select"
                          aria-label={`Trust state for ${d.mac_address}`}
                          value={d.trust_state}
                          onChange={(e) =>
                            void handleTrustChange(
                              d.mac_address,
                              e.target.value as LanDeviceItem['trust_state']
                            )
                          }
                        >
                          <option value="TRUSTED_ADMIN">TRUSTED_ADMIN</option>
                          <option value="FAMILY_PRESENCE">FAMILY_PRESENCE</option>
                          <option value="KNOWN_IOT">KNOWN_IOT</option>
                          <option value="UNKNOWN_UNTRUSTED">UNKNOWN_UNTRUSTED</option>
                        </select>
                      ) : (
                        <span className="tag-box">{d.trust_state}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
};
