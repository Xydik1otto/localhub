"""Browser request protections for the assembled application."""
import hashlib
import hmac
import os
import re
import socket
from urllib.parse import parse_qs, urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

import common

SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}
GUEST_WRITES = ('/chat/', '/rag/', '/datasets/')
ADMIN_ONLY = ('/settings', '/keys', '/creds', '/audit', '/console', '/install',
              '/composer', '/updates', '/service-updates', '/backup', '/offsite',
              '/proxy', '/apigw', '/notify', '/alerts', '/docker', '/setup')

_BROWSER_JS = r"""<script>(function(){
const token=document.querySelector('meta[name="csrf-token"]').content;
const original=window.fetch;
window.fetch=function(input,options){
 const source=input instanceof Request?input:null;
 const target=new URL(source?source.url:String(input),location.href);
 const method=String(options&&options.method||source&&source.method||'GET').toUpperCase();
 if(target.origin===location.origin&&!['GET','HEAD','OPTIONS'].includes(method)){
  options=Object.assign({},options);const headers=new Headers(options.headers||source&&source.headers||{});
  headers.set('X-CSRF-Token',token);options.headers=headers;
 }
 return original.call(this,input,options);
};
function protect(){document.querySelectorAll('form').forEach(function(form){
 if(String(form.method).toLowerCase()!=='post'||new URL(form.action,location.href).origin!==location.origin)return;
 let field=form.querySelector('input[name="_csrf"]');
 if(!field){field=document.createElement('input');field.type='hidden';field.name='_csrf';form.prepend(field)}
 field.value=token;
})}
document.addEventListener('DOMContentLoaded',function(){protect();new MutationObserver(protect).observe(document.body,{childList:true,subtree:true})},{once:true});
})();</script>"""


def csrf_token(request):
    session = request.cookies.get('lh_session') or request.cookies.get('lh_guest') or ''
    return hmac.new(common.load_auth()['secret'].encode(),
                    ('csrf:' + session).encode(), hashlib.sha256).hexdigest()


def _origin(value):
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('invalid origin')
    return parsed.scheme, parsed.hostname.lower(), parsed.port or (443 if parsed.scheme == 'https' else 80)


class WebSecurity(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        try:
            host = request.url.hostname
            allowed = os.environ.get('LOCALHUB_ALLOWED_HOSTS', '').split(',')
            allowed = {h.strip().lower() for h in allowed if h.strip()} or {
                common.HOST_IP.lower(), 'localhost', '127.0.0.1', '::1', socket.gethostname().lower()}
            if not host or host.lower() not in allowed:
                return Response('Host is not allowed', status_code=400)
            unsafe = request.method not in SAFE_METHODS
            if unsafe:
                origin = request.headers.get('origin')
                if ((origin and _origin(origin) != _origin(str(request.base_url))) or
                        request.headers.get('sec-fetch-site') == 'cross-site'):
                    return Response('Cross-origin request rejected', status_code=403)
            authenticated = False
            if request.cookies.get('lh_session') or request.cookies.get('lh_guest'):
                try:
                    authenticated = common.session_ok(request)
                except common.HTTPException as exc:
                    return RedirectResponse(exc.headers.get('Location', '/login'), 303)
            if authenticated:
                is_guest = common.session_payload(request).get('role') == 'guest'
                if is_guest and any(request.url.path == p or request.url.path.startswith(p + '/') for p in ADMIN_ONLY):
                    return Response('Administrator access required', status_code=403)
                if unsafe and is_guest and request.url.path != '/lang' and not request.url.path.startswith(GUEST_WRITES):
                    return Response('Administrator access required', status_code=403)
                if common.load_auth().get('setup_required', False) and request.url.path not in ('/setup', '/logout', '/lang', '/login'):
                    return RedirectResponse('/setup', 303)
                if unsafe:
                    supplied = request.headers.get('x-csrf-token', '')
                    if not supplied:
                        content_type = request.headers.get('content-type', '')
                        length = request.headers.get('content-length')
                        if length is None:
                            return Response('Content-Length or CSRF header required', status_code=411)
                        if int(length) > 55 * 1024 * 1024:
                            return Response('Request body is too large', status_code=413)
                        # The hidden input is inserted before file fields. Reading the
                        # body is cached by Starlette and replayed to the endpoint.
                        raw = (await request.body())[:65536]
                        if content_type.startswith('application/x-www-form-urlencoded'):
                            supplied = parse_qs(raw.decode('utf-8', errors='replace')).get('_csrf', [''])[0]
                        elif content_type.startswith('multipart/form-data'):
                            match = re.search(rb'name="_csrf"\r\n\r\n([a-f0-9]{64})\r\n', raw)
                            supplied = match.group(1).decode() if match else ''
                    if not hmac.compare_digest(csrf_token(request), supplied):
                        return Response('CSRF token missing or invalid; reload the page', status_code=403)
        except (ValueError, UnicodeError):
            return Response('Invalid request', status_code=400)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Content-Security-Policy'] = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'"
        secure = request.url.scheme == 'https' or os.environ.get('LOCALHUB_SECURE_COOKIES') == '1'
        if secure:
            response.raw_headers = [(k, v + b'; Secure' if k.lower() == b'set-cookie' and b'; secure' not in v.lower() else v)
                                    for k, v in response.raw_headers]
        if 'text/html' in response.headers.get('content-type', ''):
            body = b''.join([chunk async for chunk in response.body_iterator])
            token = csrf_token(request)
            text = body.decode('utf-8')
            text = text.replace('</head>', f'<meta name="csrf-token" content="{token}">{_BROWSER_JS}</head>', 1)
            text = re.sub(r'(<form\b[^>]*\bmethod\s*=\s*[\"\x27]?post\b[^>]*>)',
                          lambda m: m[0] + f'<input type="hidden" name="_csrf" value="{token}">', text, flags=re.I)
            response.headers['Cache-Control'] = 'no-store'
            if 'content-length' in response.headers:
                del response.headers['content-length']
            secured = HTMLResponse(text, status_code=response.status_code, background=response.background)
            secured.raw_headers = list(response.raw_headers) + [
                (b'content-length', str(len(secured.body)).encode())]
            return secured
        return response
