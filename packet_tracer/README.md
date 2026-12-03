# Packet Tracer lab files

Full step-by-step instructions: [`../docs/LAB_GUIDE.md`](../docs/LAB_GUIDE.md) (Part A).

## Topology

```
                         [Server-PT 192.168.10.10]
                                   │
 [R1 Router 2911] ──Gi0/0── [SW1 2960] ──┬── [AP1  2.4 GHz  ch 1 ]  SSID LAB-2G-CH1
   192.168.10.1                          ├── [AP2  2.4 GHz  ch 6 ]  SSID LAB-2G-CH6
   DHCP pool                             ├── [AP3  2.4 GHz  ch 11]  SSID LAB-2G-CH11
                                         └── [AP4  5 GHz    ch 36]  SSID LAB-5G
 Wireless clients: Laptop0..Laptop3, Smartphone0 (DHCP from R1, WPA2-PSK)
```

## IP plan

| Device | Address | Method |
|---|---|---|
| R1 Gi0/0 | 192.168.10.1/24 | static |
| SW1 VLAN 1 | 192.168.10.2/24 | static |
| Server | 192.168.10.10/24 | static |
| APs | management not required (L2 bridges) | - |
| Wireless clients | 192.168.10.21 - .254 | DHCP |

`router_config.txt` contains the paste-ready CLI. Save your finished topology as `wlan_lab.pkt` here
(only commit it if the Wi-Fi passphrase is a throw-away lab value).
