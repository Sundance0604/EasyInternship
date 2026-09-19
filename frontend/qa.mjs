import {fileURLToPath} from 'node:url';
import {chromium} from '@playwright/test';
const browser=await chromium.launch({channel:'chrome',headless:true});
const page=await browser.newPage({viewport:{width:1440,height:1080}});
const errors=[]; page.on('pageerror',e=>errors.push(e.message));
await page.goto('http://127.0.0.1:8765');
await page.getByRole('heading',{name:'今天，让好机会更清晰。'}).waitFor();
await page.screenshot({path:fileURLToPath(new URL('../data/qa/react-dashboard.png',import.meta.url)),fullPage:true});
for(const title of ['信息来源','筛选条件','职位列表','公众号文章','Gmail 草稿','设置']){
 await page.getByRole('button',{name:new RegExp('^'+title+'(?:\\s+\\d+)?$')}).click();
 await page.locator('h1').waitFor();
}
await page.getByRole('button',{name:/^Gmail 草稿/}).click();
await page.screenshot({path:fileURLToPath(new URL('../data/qa/react-gmail.png',import.meta.url)),fullPage:true});
await page.getByRole('button',{name:'信息来源',exact:true}).click();
console.log('Sources visible:',await page.locator('.source-card').count());
await page.getByRole('button',{name:'工作台',exact:true}).click();
await page.setViewportSize({width:390,height:844});
await page.screenshot({path:fileURLToPath(new URL('../data/qa/react-mobile.png',import.meta.url)),fullPage:true});
const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth);
console.log(JSON.stringify({pages:7,browserErrors:errors,mobileHorizontalOverflow:overflow}));
await browser.close();
if(errors.length||overflow)process.exit(1);
