using System.Runtime.InteropServices;
using System.Text;

namespace ClawBox.Desktop.Services;

public sealed class CurrentWifiException(string message, bool locationAccessDenied = false) : Exception(message)
{
    public bool LocationAccessDenied { get; } = locationAccessDenied;
}

/// <summary>Reads the currently connected WLAN SSID without reading stored credentials.</summary>
public static class CurrentWifi
{
    private const uint ErrorAccessDenied = 5;

    [DllImport("wlanapi.dll")] private static extern uint WlanOpenHandle(uint version, IntPtr reserved, out uint negotiated, out IntPtr handle);
    [DllImport("wlanapi.dll")] private static extern uint WlanEnumInterfaces(IntPtr handle, IntPtr reserved, out IntPtr list);
    [DllImport("wlanapi.dll")] private static extern uint WlanQueryInterface(IntPtr handle, ref Guid id, int opcode, IntPtr reserved, out int size, out IntPtr data, out int valueType);
    [DllImport("wlanapi.dll")] private static extern void WlanFreeMemory(IntPtr memory);
    [DllImport("wlanapi.dll")] private static extern uint WlanCloseHandle(IntPtr handle, IntPtr reserved);

    public static (string Name, string Bytes) Read()
    {
        if (WlanOpenHandle(2, IntPtr.Zero, out _, out IntPtr handle) != 0)
            throw new CurrentWifiException("无法读取电脑当前 Wi-Fi，请检查无线网络权限。");
        bool connected = false;
        bool locationAccessDenied = false;
        try
        {
            if (WlanEnumInterfaces(handle, IntPtr.Zero, out IntPtr list) != 0)
                throw new CurrentWifiException("无法读取电脑无线网卡。");
            try
            {
                int count = Marshal.ReadInt32(list);
                for (int i = 0; i < count; i++)
                {
                    IntPtr item = IntPtr.Add(list, 8 + i * 532);
                    if (Marshal.ReadInt32(item, 528) != 1) continue;
                    connected = true;
                    Guid id = Marshal.PtrToStructure<Guid>(item);
                    uint error = WlanQueryInterface(handle, ref id, 7, IntPtr.Zero, out int size, out IntPtr data, out _);
                    if (error != 0)
                    {
                        locationAccessDenied |= error == ErrorAccessDenied;
                        continue;
                    }
                    try
                    {
                        if (size < 556) continue;
                        int length = Marshal.ReadInt32(data, 520);
                        if (length is < 1 or > 32) continue;
                        byte[] bytes = new byte[length];
                        Marshal.Copy(IntPtr.Add(data, 524), bytes, 0, length);
                        return (Encoding.UTF8.GetString(bytes), Convert.ToBase64String(bytes));
                    }
                    finally { WlanFreeMemory(data); }
                }
            }
            finally { WlanFreeMemory(list); }
        }
        finally { WlanCloseHandle(handle, IntPtr.Zero); }
        if (locationAccessDenied)
            throw new CurrentWifiException("Windows 未允许应用读取当前 Wi-Fi。请开启定位服务和桌面应用的位置访问。", locationAccessDenied: true);
        if (!connected)
            throw new CurrentWifiException("电脑当前没有连接 Wi-Fi，请先连接 Wi-Fi 再重试。");
        throw new CurrentWifiException("无法读取电脑当前 Wi-Fi，请重新连接 Wi-Fi 后重试。");
    }
}
