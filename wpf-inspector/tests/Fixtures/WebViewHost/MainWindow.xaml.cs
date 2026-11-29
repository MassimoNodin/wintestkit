using System;
using System.IO;
using System.Windows;
using Microsoft.Web.WebView2.Core;

namespace WebViewHost;

public partial class MainWindow : Window
{
    public MainWindow() => InitializeComponent();

    private async void Window_Loaded(object sender, RoutedEventArgs e)
    {
        var dataFolder = Path.Combine(Path.GetTempPath(), "wtk-webview-host");
        var environment = await CoreWebView2Environment.CreateAsync(userDataFolder: dataFolder);
        await WebView.EnsureCoreWebView2Async(environment);
        WebView.CoreWebView2.SetVirtualHostNameToFolderMapping(
            "app.example", Path.Combine(AppContext.BaseDirectory, "Content"),
            CoreWebView2HostResourceAccessKind.DenyCors);
        WebView.Source = new Uri("https://app.example/index.html");
    }
}
