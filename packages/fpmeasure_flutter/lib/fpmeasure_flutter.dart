import 'dart:async';
import 'dart:convert';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

/// Call after the host application's applicable consent gate. Never gates UI.
/// Product IDs are public routing identifiers; no management key belongs in an app.
class Fpmeasure {
  final Uri baseUrl;
  final String productId;
  final http.Client _client;
  final bool _ownsClient;
  Future<String>? _inflight;
  static const _channel = MethodChannel('fpmeasure/install_referrer');

  Fpmeasure(
      {required this.baseUrl, required this.productId, http.Client? client})
      : _client = client ?? http.Client(),
        _ownsClient = client == null {
    if (baseUrl.scheme != 'https' ||
        baseUrl.host.isEmpty ||
        baseUrl.userInfo.isNotEmpty ||
        baseUrl.hasQuery ||
        baseUrl.hasFragment ||
        (baseUrl.path.isNotEmpty && baseUrl.path != '/')) {
      throw ArgumentError('Use an HTTPS service origin');
    }
    if (productId.isEmpty) throw ArgumentError('Product ID is required');
  }

  Future<String> trackFirstOpen({required bool consentGranted}) {
    if (!consentGranted) return Future.value('consent_required');
    return _inflight ??= _track().whenComplete(() => _inflight = null);
  }

  Future<String> _track() async {
    try {
      final data = await _channel.invokeMapMethod<String, dynamic>(
          'getReferrer',
          {'product_id': productId}).timeout(const Duration(seconds: 10));
      if (data == null) return 'unsupported';
      if (data['reported'] == true) return 'already_reported';
      final raw = data['referrer'];
      final installation = data['installation_id'];
      if (raw is! String || installation is! String || installation.isEmpty) {
        return 'no_matching_referral';
      }
      final params = Uri.splitQueryString(raw);
      final all = Uri(query: raw).queryParametersAll;
      if (all['fp_product']?.length != 1 ||
          all['fp_click']?.length != 1 ||
          params['fp_product'] != productId ||
          (params['fp_click'] ?? '').isEmpty) {
        return 'no_matching_referral';
      }
      final response = await _client
          .post(baseUrl.resolve('/v1/installs'),
              headers: {'Content-Type': 'application/json'},
              body: jsonEncode({
                'product_id': productId,
                'installation_id': installation,
                'platform': 'android',
                'referral_token': params['fp_click'],
              }))
          .timeout(const Duration(seconds: 10));
      if (response.statusCode != 200) return 'retry_later';
      final result = jsonDecode(response.body);
      if (result is! Map || result['attributed'] != true) return 'retry_later';
      await _channel.invokeMethod<void>('markAttributed',
          {'product_id': productId}).timeout(const Duration(seconds: 3));
      return 'attributed';
    } on MissingPluginException {
      return 'unsupported';
    } on FormatException {
      return 'no_matching_referral';
    } catch (_) {
      // Leave the persistent acknowledgement unset; retry on a later consented launch.
      return 'retry_later';
    }
  }

  void dispose() {
    if (_ownsClient) _client.close();
  }
}
