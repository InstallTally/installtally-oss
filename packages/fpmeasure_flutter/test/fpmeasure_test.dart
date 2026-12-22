import 'dart:convert';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:fpmeasure_flutter/fpmeasure_flutter.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('fpmeasure/install_referrer');
  var reads = 0;
  var marks = 0;
  var referrer = 'fp_product=product-one&fp_click=opaque-token';
  setUp(() {
    reads = 0;
    marks = 0;
    referrer = 'fp_product=product-one&fp_click=opaque-token';
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'markAttributed') {
        marks++;
        return null;
      }
      reads++;
      return {
        'installation_id': 'persisted-anonymous-uuid',
        'referrer': referrer,
        'reported': false
      };
    });
  });
  test('no consent means no referrer access and no network', () async {
    final sdk = Fpmeasure(
        baseUrl: Uri.parse('https://links.example.com'),
        productId: 'product-one',
        client: MockClient((_) async => throw StateError('network called')));
    expect(await sdk.trackFirstOpen(consentGranted: false), 'consent_required');
    expect(reads, 0);
  });
  test(
      'sends only scoped referral and anonymous install ID; acknowledges success',
      () async {
    final sdk = Fpmeasure(
        baseUrl: Uri.parse('https://links.example.com'),
        productId: 'product-one',
        client: MockClient((r) async {
          expect(r.url.toString(), 'https://links.example.com/v1/installs');
          expect(jsonDecode(r.body), {
            'product_id': 'product-one',
            'installation_id': 'persisted-anonymous-uuid',
            'platform': 'android',
            'referral_token': 'opaque-token'
          });
          return http.Response('{"attributed":true,"duplicate":false}', 200);
        }));
    expect(await sdk.trackFirstOpen(consentGranted: true), 'attributed');
    expect(marks, 1);
  });
  test('wrong product and duplicate referrer fields never reach server',
      () async {
    final sdk = Fpmeasure(
        baseUrl: Uri.parse('https://links.example.com'),
        productId: 'product-one',
        client: MockClient((_) async => throw StateError('network called')));
    referrer = 'fp_product=other&fp_click=opaque-token';
    expect(
        await sdk.trackFirstOpen(consentGranted: true), 'no_matching_referral');
    referrer = 'fp_product=product-one&fp_click=one&fp_click=two';
    expect(
        await sdk.trackFirstOpen(consentGranted: true), 'no_matching_referral');
    expect(marks, 0);
  });
  test('network failure keeps native state retryable', () async {
    final sdk = Fpmeasure(
        baseUrl: Uri.parse('https://links.example.com'),
        productId: 'product-one',
        client: MockClient((_) async => http.Response('unavailable', 503)));
    expect(await sdk.trackFirstOpen(consentGranted: true), 'retry_later');
    expect(marks, 0);
  });
  test('rejects insecure remote endpoint', () {
    expect(
        () =>
            Fpmeasure(baseUrl: Uri.parse('http://example.com'), productId: 'p'),
        throwsArgumentError);
  });
}
