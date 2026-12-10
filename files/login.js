const $=id=>document.getElementById(id),button=document.querySelector('button');
$('form').onsubmit=async e=>{
 e.preventDefault();button.disabled=true;$('msg').textContent='Checking\u2026';
 try{const r=await fetch('/api/login',{method:'POST',headers:{'X-PC-Control':'1'},body:$('password').value});
  $('msg').textContent=(await r.json()).message;
  // Leaving the page after success is what makes the phone offer to save the password.
  if(r.ok)$('form').hidden=true;  // a form that goes away is what offers to save the password
  if(r.ok||r.status===409){setTimeout(()=>location.assign('/'),r.ok?6000:1000);return}}
 catch(err){$('msg').textContent='Could not reach the PC'}
 $('password').value='';button.disabled=false};
