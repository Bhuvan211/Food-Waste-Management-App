// Purpose: Connect the Android app to the configured Food Waste Management web server.
// Depends on: Android WebView, INTERNET permission, and the configured private Wi-Fi server URL.
// Launched by: The Android launcher through AndroidManifest.xml.
package edu.campus.foodwaste;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.InputMethodManager;
import android.content.Context;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import java.net.InetAddress;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.UnknownHostException;
import java.util.Locale;

public class MainActivity extends Activity {
	private static final String PREFERENCES_NAME = "food_waste_android";
	private static final String SERVER_URL_KEY = "server_url";
	private static final String DEFAULT_SERVER_URL = "http://10.2.37.93:8000";
	private static final String LEGACY_DEFAULT_SERVER_URL = "http://192.168.0.4:8000";
	private LinearLayout rootLayout;
	private WebView webView;
	private String serverUrl;

	// Restore a custom server or open the configured Wi-Fi server, replacing the previous default.
	// Input: Android activity state. Return: none. Errors: invalid saved URLs fall back to the configured server.
	@Override
	protected void onCreate(Bundle savedInstanceState) {
		super.onCreate(savedInstanceState);
		getWindow().setStatusBarColor(Color.rgb(31, 111, 84));
		getWindow().setNavigationBarColor(Color.rgb(20, 32, 27));
		if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.R) {
			getWindow().setDecorFitsSystemWindows(true);
		}
		rootLayout = new LinearLayout(this);
		rootLayout.setOrientation(LinearLayout.VERTICAL);
		rootLayout.setBackgroundColor(Color.WHITE);
		setContentView(rootLayout);

		SharedPreferences preferences = getSharedPreferences(PREFERENCES_NAME, MODE_PRIVATE);
		String savedUrl = preferences.getString(SERVER_URL_KEY, DEFAULT_SERVER_URL);
		serverUrl = savedUrl != null && !savedUrl.equals(LEGACY_DEFAULT_SERVER_URL) && isAllowedServerUrl(savedUrl)
				? savedUrl
				: DEFAULT_SERVER_URL;
		preferences.edit().putString(SERVER_URL_KEY, serverUrl).apply();
		showWebApp();
	}

	// Navigate back in the web app before leaving the Android activity.
	// Input: Android back-button event. Return: none. Errors: none.
	@Override
	public void onBackPressed() {
		if (webView != null && webView.canGoBack()) {
			webView.goBack();
			return;
		}
		super.onBackPressed();
	}

	// Show the server-address form when the user chooses to change the configured server.
	// Input: none. Return: none. Errors: view creation errors propagate to Android.
	private void showServerSetup() {
		rootLayout.removeAllViews();
		addText(rootLayout, "Change server", 26, Color.rgb(20, 32, 27), true, 28, 32, 28, 8);
		addText(rootLayout, "Update the kitchen server address used by this app.", 16, Color.DKGRAY, false, 28, 0, 28, 20);

		EditText addressField = new EditText(this);
		addressField.setSingleLine(true);
		addressField.setTextSize(16);
		addressField.setText(serverUrl == null ? DEFAULT_SERVER_URL : serverUrl);
		addressField.setHint("http://192.168.1.10:8000");
		addressField.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
		addressField.setAutofillHints("url");
		addressField.setPadding(dp(14), dp(12), dp(14), dp(12));
		LinearLayout.LayoutParams addressParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
		addressParams.setMargins(dp(24), dp(8), dp(24), dp(12));
		rootLayout.addView(addressField, addressParams);

		Button connectButton = new Button(this);
		connectButton.setText("Connect");
		connectButton.setTextColor(Color.WHITE);
		connectButton.setBackgroundTintList(android.content.res.ColorStateList.valueOf(Color.rgb(31, 111, 84)));
		LinearLayout.LayoutParams buttonParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
		buttonParams.setMargins(dp(24), dp(4), dp(24), dp(12));
		rootLayout.addView(connectButton, buttonParams);

		addText(rootLayout, "Use the computer's Wi-Fi address, not 127.0.0.1 or localhost. This app is currently configured for " + serverUrl + ". Keep both devices on the same trusted Wi-Fi. HTTP does not encrypt traffic; use HTTPS in production.", 14, Color.DKGRAY, false, 28, 8, 28, 16);
		connectButton.setOnClickListener(view -> connectToServer(addressField.getText().toString()));
	}

	// Validate and save the user's server address, then load the web app.
	// Input: address entered in the setup field. Return: none. Errors: invalid or unsafe addresses show a message.
	private void connectToServer(String enteredAddress) {
		String candidate = enteredAddress.trim();
		if (candidate.isEmpty()) {
			Toast.makeText(this, "Enter the kitchen server address.", Toast.LENGTH_LONG).show();
			return;
		}
		if (!candidate.contains("://")) {
			candidate = "http://" + candidate;
		}
		if (!isAllowedServerUrl(candidate)) {
			Toast.makeText(this, "Use HTTPS, or an HTTP address on your private Wi-Fi network.", Toast.LENGTH_LONG).show();
			return;
		}

		serverUrl = candidate;
		getSharedPreferences(PREFERENCES_NAME, MODE_PRIVATE).edit().putString(SERVER_URL_KEY, serverUrl).apply();
		View focusedView = getCurrentFocus();
		if (focusedView != null) {
			InputMethodManager keyboard = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
			if (keyboard != null) {
				keyboard.hideSoftInputFromWindow(focusedView.getWindowToken(), 0);
			}
		}
		showWebApp();
	}

	// Allow HTTPS servers and private-network HTTP servers only.
	// Input: candidate server URL. Return: true for a supported safe address. Errors: malformed addresses return false.
	private boolean isAllowedServerUrl(String candidate) {
		try {
			URI address = new URI(candidate);
			String scheme = address.getScheme();
			String host = address.getHost();
			if (scheme == null || host == null || address.getUserInfo() != null || address.getFragment() != null) {
				return false;
			}
			scheme = scheme.toLowerCase(Locale.ROOT);
			String normalizedHost = host.toLowerCase(Locale.ROOT);
			if (normalizedHost.equals("localhost") || normalizedHost.endsWith(".localhost")) {
				return false;
			}
			if (scheme.equals("https")) {
				if (host.matches("[0-9.]+") || host.contains(":")) {
					InetAddress[] addresses = InetAddress.getAllByName(host);
					for (InetAddress ipAddress : addresses) {
						if (ipAddress.isLoopbackAddress() || ipAddress.isAnyLocalAddress()) {
							return false;
						}
					}
				}
				return true;
			}
			if (!scheme.equals("http")) {
				return false;
			}
			if (normalizedHost.endsWith(".local")) {
				return true;
			}
			InetAddress ipAddress = InetAddress.getByName(host);
			return ipAddress.getHostAddress().equalsIgnoreCase(host)
					&& ipAddress.isSiteLocalAddress()
					&& !ipAddress.isLoopbackAddress()
					&& !ipAddress.isAnyLocalAddress()
					&& !ipAddress.isLinkLocalAddress();
		} catch (URISyntaxException | UnknownHostException error) {
			return false;
		}
	}

	// Create the top bar and WebView that display the existing server-side app.
	// Input: none. Return: none. Errors: WebView creation and loading errors are surfaced in the view.
	private void showWebApp() {
		rootLayout.removeAllViews();
		LinearLayout toolbar = new LinearLayout(this);
		toolbar.setGravity(Gravity.CENTER_VERTICAL | Gravity.RIGHT);
		toolbar.setPadding(dp(8), dp(2), dp(12), dp(2));
		toolbar.setBackgroundColor(Color.rgb(238, 247, 241));

		Button serverButton = new Button(this);
		serverButton.setText("Server");
		serverButton.setTextSize(12);
		serverButton.setMinHeight(dp(40));
		serverButton.setOnClickListener(view -> showServerSetup());
		toolbar.addView(serverButton, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(40)));
		rootLayout.addView(toolbar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(44)));

		ProgressBar loadingBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
		loadingBar.setIndeterminate(true);
		rootLayout.addView(loadingBar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));

		webView = new WebView(this);
		WebSettings settings = webView.getSettings();
		settings.setJavaScriptEnabled(true);
		settings.setDomStorageEnabled(true);
		settings.setAllowFileAccess(false);
		settings.setAllowContentAccess(false);
		settings.setSupportMultipleWindows(false);
		settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
		webView.setWebViewClient(new WebViewClient() {
			// Keep same-origin app pages inside the WebView and open other web addresses externally.
			// Input: requested web resource. Return: true when handled outside, false for the app origin.
			// Errors: unsupported external apps show a short message.
			@Override
			public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
				Uri target = request.getUrl();
				Uri origin = Uri.parse(serverUrl);
				if (sameOrigin(target, origin)) {
					return false;
				}
				if ("http".equals(target.getScheme()) || "https".equals(target.getScheme())) {
					try {
						startActivity(new Intent(Intent.ACTION_VIEW, target));
					} catch (ActivityNotFoundException error) {
						Toast.makeText(MainActivity.this, "No browser is available for this link.", Toast.LENGTH_LONG).show();
					}
				}
				return true;
			}

			// Hide the loading indicator after the requested page finishes.
			// Input: loaded WebView and final URL. Return: none. Errors: none.
			@Override
			public void onPageFinished(WebView view, String url) {
				loadingBar.setVisibility(View.GONE);
			}
		});
		rootLayout.addView(webView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
		webView.loadUrl(serverUrl);
	}

	// Compare scheme, host, and effective port to prevent pages leaving the configured server origin.
	// Inputs: target URL and configured origin. Return: true when origins match. Errors: invalid ports return false.
	private boolean sameOrigin(Uri target, Uri origin) {
		int targetPort = target.getPort() == -1 ? ("https".equals(target.getScheme()) ? 443 : 80) : target.getPort();
		int originPort = origin.getPort() == -1 ? ("https".equals(origin.getScheme()) ? 443 : 80) : origin.getPort();
		return target.getScheme() != null
				&& target.getScheme().equalsIgnoreCase(origin.getScheme())
				&& target.getHost() != null
				&& target.getHost().equalsIgnoreCase(origin.getHost())
				&& targetPort == originPort;
	}

	// Add a consistently styled text view with simple dp-based spacing.
	// Inputs: parent, text, size, colour, bold flag, and margins. Return: the created view. Errors: none.
	private TextView addText(LinearLayout parent, String text, int sizeSp, int colour, boolean bold, int left, int top, int right, int bottom) {
		TextView label = new TextView(this);
		label.setText(text);
		label.setTextSize(sizeSp);
		label.setTextColor(colour);
		if (bold) {
			label.setTypeface(null, android.graphics.Typeface.BOLD);
		}
		LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
		params.setMargins(dp(left), dp(top), dp(right), dp(bottom));
		parent.addView(label, params);
		return label;
	}

	// Convert a density-independent dimension into this device's pixel units.
	// Input: dimension in dp. Return: pixel dimension. Errors: none.
	private int dp(int value) {
		return Math.round(value * getResources().getDisplayMetrics().density);
	}
}
